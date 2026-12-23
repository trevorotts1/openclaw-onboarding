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
  guard     no auto path: update-skills.sh / converter never name retire-agent
  accts     channel accounts (P3w): telegram-only / buzz-only / both removed
            under --force from all config copies, shared account refuses rc3
            even --force; token sentinel never in stdout or the receipt
  list-no-id list-shape row with agentId but no accountId/id: removed under
            --force (receipt truthful), undo restores at original index
  default   candidate that is its channel defaultAccount refuses rc3 even
            --force (generalized #4507 guard), tree unchanged
  undo-pos  undo reinserts accounts at original position (dict middle and
            list head round-trip byte-for-byte)
  gw-down   no openclaw on PATH, no --force: rc2, tree hashes unchanged
  gw-drop   stub gateway records agents.delete {deleteFiles:false}; the id
            leaves the gateway list before the config scrub lands
  gw-force  gateway down + --force: retires loudly, receipt skipped-force
  stub      empty stub removed; non-empty stub refused rc2 and kept
  rescan    fake gateway restart-rescan after retire: 0 stubs recreated,
            live agents still registered; undo note prints re-register line

  move      retire is a rename: source absent, dest hashes equal the folder
  dedupe-a  duplicate pair, newer SOURCE file wins at dest, source gone
  dedupe-b  duplicate pair, newer DEST file kept, source gone
  dedupe-c  identical duplicate pair: source removed, receipt lists it
  dedupe-d  retire on a duplicate pair dedupes instead of refusing rc2
  dedupe-e  --dedupe-agents-retired sweep merges without --agent
"""
import hashlib
import json
import time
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
TGONLY = "tg-only-agent"
BUZZONLY = "buzz-only-agent"
BOTH = "both-agent"
SHARED = "shared-agent"
TOKEN_SENTINEL = "SENTINEL-TOKEN-DO-NOT-PRINT-12345"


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


def build_box(root, with_db=True, cfg_cron=False):
    root = Path(root)
    cfg = base_cfg(cron_jobs=[{"id": "c1", "name": "cfg-on", "agent": CFGCRON, "enabled": True}] if cfg_cron else [])
    write_json(root / "openclaw.json", cfg)
    # Restorable twins carry the same entry+bindings (the Dec 10-11 lesson).
    write_json(str(root / "openclaw.json") + ".bak", cfg)
    write_json(str(root / "openclaw.json") + ".last-good", cfg)
    if with_db:
        make_db(root)
    for agent_id in ("main", TARGET, CLEAN, CFGCRON):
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

    def run_cmd(self, root, *args, gw=None):
        env = dict(os.environ)
        env["PATH"] = str(gw or self.bin)
        for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
            env.pop(key, None)
        # Short bounded waits: fixtures must never burn the real budgets.
        env.update({"OC_CONVERT_GATEWAY_WAIT_SECONDS": "0.2",
                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.05",
                    "OC_CONVERT_DELETE_POLL_SECONDS": "0.2",
                    "OC_CONVERT_DELETE_POLL_INTERVAL": "0.05",
                    "OC_CONVERT_DELETE_TIMEOUT": "5"})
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
        gwbin, _roster, _calls = self.gw_dir("clean")
        proc = self.run_cmd(root, "--agent", CLEAN, gw=gwbin)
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
        gwbin, _roster, _calls = self.gw_dir("forced")
        proc = self.run_cmd(root, "--agent", TARGET, "--force", gw=gwbin)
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
        again = self.run_cmd(root, "--agent", TARGET, "--force", gw=gwbin)
        self.assertEqual(again.returncode, 2, again.stdout + again.stderr)
        self.assertEqual(sha_tree(root), mid)
        # Undo restores every file byte-for-byte and the DB rows exactly.
        undone = self.run_cmd(root, "--agent", TARGET, "--undo", gw=gwbin)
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
        gwbin, _roster, _calls = self.gw_dir("cfgcron")
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", CFGCRON)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)
        proc = self.run_cmd(root, "--agent", CFGCRON, "--force", gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertEqual(cfg["cron"]["jobs"], [])
        proc = self.run_cmd(root, "--agent", CFGCRON, "--undo", gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {k: v for k, v in sha_tree(root).items() if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)
        self.assertTrue((root / "agents-retired" / CFGCRON / "retire-receipt.json").is_file())

    # --- P2C: stub gateway (fake RPC + process-held registration) ----------
    def gw_dir(self, name, down=False):
        """A fake `openclaw` on PATH. Keeps a roster file; `agents list`
        prints it, `gateway call agents.delete` records its --params to
        calls.jsonl and removes that id from the roster. A down gateway
        fails every call rc1 (the unreachable path)."""
        gwbin = self.tmp / name / "bin"
        gwbin.mkdir(parents=True, exist_ok=True)
        roster = self.tmp / name / "roster.json"
        calls = self.tmp / name / "calls.jsonl"
        roster.write_text(json.dumps(
            {"agents": [{"id": a} for a in ("main", TARGET, CLEAN, CFGCRON)]}))
        script = '''#!%s
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
root = os.path.dirname(here)
roster_p = os.path.join(root, "roster.json")
calls_p = os.path.join(root, "calls.jsonl")
DOWN = %r
args = sys.argv[1:]
if DOWN:
    print("gateway unreachable (fake down)", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["agents", "list"]:
    print(open(roster_p).read())
    sys.exit(0)
if args[:2] == ["gateway", "call"] and len(args) > 2 and args[2] == "agents.delete":
    params = {}
    if "--params" in args:
        params = json.loads(args[args.index("--params") + 1])
    with open(calls_p, "a") as fh:
        fh.write(json.dumps({"method": "agents.delete", "params": params}) + "\\n")
    data = json.load(open(roster_p))
    data["agents"] = [a for a in data.get("agents", []) if a.get("id") != params.get("agentId")]
    json.dump(data, open(roster_p, "w"))
    print("ok")
    sys.exit(0)
print("fake openclaw: unhandled " + " ".join(args), file=sys.stderr)
sys.exit(1)
''' % (sys.executable, down)
        exe = gwbin / "openclaw"
        exe.write_text(script)
        exe.chmod(0o755)
        return gwbin, roster, calls

    def rescan(self, roster, root):
        """Fake gateway restart: re-register every agents/<id> folder the
        roster scan would find (config entries union folder scan), reading
        the live config -- the shape that recreated stubs on the real box."""
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        known = {row.get("id") for row in json.loads(Path(roster).read_text()).get("agents", [])}
        agents_dir = Path(root) / "agents"
        scanned = {p.name for p in agents_dir.iterdir() if p.is_dir()} if agents_dir.is_dir() else set()
        registered = known | (set((cfg.get("agents") or {}).get("entries") or {}) & scanned)
        return registered & scanned

    def test_gateway_down_refuses_nothing_changed(self):
        root = self.fresh("gwdown")
        gwbin, _roster, _calls = self.gw_dir("gwdown", down=True)
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", CLEAN, gw=gwbin)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("gateway unreachable", proc.stdout)
        self.assertEqual(sha_tree(root), before)
        self.assertFalse((root / "agents-retired").exists())

    def test_gateway_drop_records_deletefiles_false(self):
        root = self.fresh("gwclean")
        gwbin, roster, calls = self.gw_dir("gwclean")
        proc = self.run_cmd(root, "--agent", CLEAN, gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rows = [json.loads(line) for line in calls.read_text().splitlines() if line.strip()]
        self.assertEqual(rows, [{"method": "agents.delete",
                                 "params": {"agentId": CLEAN, "deleteFiles": False}}])
        self.assertNotIn(CLEAN, {a["id"] for a in json.loads(roster.read_text())["agents"]})
        receipt = json.loads((root / "agents-retired" / CLEAN / "retire-receipt.json").read_text())
        self.assertEqual(receipt["gatewayDrop"]["status"], "dropped")
        self.assertEqual(receipt["stubSweep"]["status"], "gone")

    def test_gateway_down_force_retires_loudly(self):
        root = self.fresh("gwforce")
        gwbin, _roster, _calls = self.gw_dir("gwforce", down=True)
        proc = self.run_cmd(root, "--agent", CLEAN, "--force", gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("WARNING --force", proc.stdout)
        receipt = json.loads((root / "agents-retired" / CLEAN / "retire-receipt.json").read_text())
        self.assertEqual(receipt["gatewayDrop"]["status"], "skipped-force")
        self.assertTrue((root / "agents-retired" / CLEAN / "MEMORY.md").is_file())

    def make_stub(self, root, agent_id, chunks=0, sources=0):
        folder = Path(root) / "agents" / agent_id / "agent"
        folder.mkdir(parents=True, exist_ok=True)
        db = folder / "openclaw-agent.sqlite"
        con = sqlite3.connect(str(db))
        try:
            con.execute("CREATE TABLE memory_chunks (id INTEGER PRIMARY KEY, text TEXT)")
            con.execute("CREATE TABLE sources (id INTEGER PRIMARY KEY, path TEXT)")
            for i in range(chunks):
                con.execute("INSERT INTO memory_chunks (text) VALUES (?)", ("chunk",))
            for i in range(sources):
                con.execute("INSERT INTO sources (path) VALUES (?)", ("/x",))
            con.commit()
        finally:
            con.close()
        return db

    def retire_clean_with_gw(self, name):
        root = self.fresh(name)
        gwbin, roster, calls = self.gw_dir(name)
        proc = self.run_cmd(root, "--agent", CLEAN, gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return root, gwbin, roster, calls

    def test_empty_stub_cleaned_removed_nonempty_refused(self):
        root, gwbin, _roster, _calls = self.retire_clean_with_gw("stubempty")
        self.make_stub(root, CLEAN, chunks=0, sources=0)
        proc = self.run_cmd(root, "--agent", CLEAN, "--cleanup-stubs", gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((root / "agents" / CLEAN).exists())
        receipt = json.loads((root / "agents-retired" / CLEAN / "retire-receipt.json").read_text())
        self.assertEqual(receipt["stubCleanup"]["status"], "removed")
        self.assertTrue((root / "agents-retired" / CLEAN / "MEMORY.md").is_file())
        # Non-empty store: refused rc2, folder kept byte-for-byte.
        root2, gwbin2, _r2, _c2 = self.retire_clean_with_gw("stubfull")
        db = self.make_stub(root2, CLEAN, chunks=3, sources=0)
        before = db.read_bytes()
        proc = self.run_cmd(root2, "--agent", CLEAN, "--cleanup-stubs", gw=gwbin2)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("NOT empty", proc.stdout)
        self.assertEqual(db.read_bytes(), before)
        self.assertTrue((root2 / "agents" / CLEAN).is_dir())

    def test_restart_rescan_recreates_no_stub(self):
        root, gwbin, roster, _calls = self.retire_clean_with_gw("rescan")
        # The gateway held no handle: a restart rescan finds no folder and
        # no config entry for the retired id, while live agents register.
        registered = self.rescan(roster, root)
        self.assertNotIn(CLEAN, registered)
        self.assertEqual(registered, {"main", TARGET, CFGCRON})
        self.assertFalse((root / "agents" / CLEAN).exists())
        # Undo restores config+folder and prints the re-register note; the
        # gateway re-registers from config on reload (rescan sees it back).
        undone = self.run_cmd(root, "--agent", CLEAN, "--undo", gw=gwbin)
        self.assertEqual(undone.returncode, 0, undone.stdout + undone.stderr)
        self.assertIn("re-registers from config", undone.stdout)
        self.assertTrue((root / "agents" / CLEAN / "MEMORY.md").is_file())
        self.assertIn(CLEAN, self.rescan(roster, root))
    def _duplicate(self, root, agent_id, newer):
        """Copy-era duplicate: agents/<id> survives beside agents-retired/<id>.

        The config no longer names the agent: one it still names is live, and
        U30 never merges a live agent away.
        MEMORY.md diverges (set mtime by `newer`); sessions/s1.json identical;
        extra.txt source-only; destonly.txt dest-only. Returns both folders.
        """
        src = root / "agents" / agent_id
        dest = root / "agents-retired" / agent_id
        for suffix in ("", ".bak", ".last-good"):
            cfg = json.loads(Path(str(root / "openclaw.json") + suffix).read_text())
            del cfg["agents"]["entries"][agent_id]
            write_json(str(root / "openclaw.json") + suffix, cfg)
        shutil.copytree(src, dest)
        (src / "extra.txt").write_text("source only\n", encoding="utf-8")
        (dest / "destonly.txt").write_text("dest only\n", encoding="utf-8")
        old = time.time() - 1000
        new = time.time()
        if newer == "source":
            (dest / "MEMORY.md").write_text("OLD DEST\n", encoding="utf-8")
            (src / "MEMORY.md").write_text("NEW SOURCE\n", encoding="utf-8")
            os.utime(dest / "MEMORY.md", (old, old))
            os.utime(src / "MEMORY.md", (new, new))
        elif newer == "dest":
            (src / "MEMORY.md").write_text("OLD SOURCE\n", encoding="utf-8")
            (dest / "MEMORY.md").write_text("NEW DEST\n", encoding="utf-8")
            os.utime(src / "MEMORY.md", (old, old))
            os.utime(dest / "MEMORY.md", (new, new))
        return src, dest

    def _acct_box(self, name, channels, bindings, agents):
        root = self.tmp / name / ".openclaw"
        cfg = {"channels": channels, "agents": {"entries": agents},
               "bindings": bindings, "cron": {"jobs": []}}
        write_json(root / "openclaw.json", cfg)
        write_json(str(root / "openclaw.json") + ".bak", cfg)
        write_json(str(root / "openclaw.json") + ".last-good", cfg)
        for agent_id in agents:
            folder = root / "agents" / agent_id
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "MEMORY.md").write_text("# %s\n" % agent_id, encoding="utf-8")
        return root

    def _check_acct_retire(self, root, agent_id, channel, account_key,
                           expect_gone=True):
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", agent_id)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)
        self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
        proc = self.run_cmd(root, "--agent", agent_id, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
        archived = root / "agents-retired" / agent_id
        receipt_text = (archived / "retire-receipt.json").read_text()
        self.assertNotIn(TOKEN_SENTINEL, receipt_text)
        receipt = json.loads(receipt_text)
        removed = {(r["channel"], r["accountId"])
                   for r in receipt.get("channelAccountsRemoved") or []}
        self.assertIn((channel, account_key), removed)
        for suffix in ("", ".bak", ".last-good"):
            cfg = json.loads(pathlib.Path(str(root / "openclaw.json") + suffix).read_text())
            accounts = (cfg.get("channels") or {}).get(channel, {}).get("accounts") or {}
            if expect_gone:
                self.assertNotIn(account_key, accounts, suffix)
                self.assertNotIn(TOKEN_SENTINEL,
                                 pathlib.Path(str(root / "openclaw.json") + suffix).read_text())
            else:
                self.assertIn(account_key, accounts, suffix)
        # Full row (token included) lives only in the archived export.
        export = json.loads((archived / "channel-accounts-export.json").read_text())
        self.assertTrue(any(a["accountId"] == account_key for a in export["accounts"]))
        proc = self.run_cmd(root, "--agent", agent_id, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        accounts = (cfg.get("channels") or {}).get(channel, {}).get("accounts") or {}
        self.assertIn(account_key, accounts)
        self.assertEqual(accounts[account_key].get("botToken"), TOKEN_SENTINEL)
        after = {k: v for k, v in sha_tree(root).items()
                 if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)

    def test_channel_accounts_telegram_only(self):
        # Live shape: account key == agent id, binding names it explicitly.
        root = self._acct_box(
            "acct-tg",
            {"telegram": {"enabled": True, "defaultAccount": "default",
                          "accounts": {
                              "default": {"botToken": "111:other"},
                              TGONLY: {"name": "TG only", "botToken": TOKEN_SENTINEL,
                                       "enabled": True}}}},
            [{"agentId": TGONLY,
              "match": {"channel": "telegram", "accountId": TGONLY}}],
            {"main": {"name": "CEO"}, TGONLY: {"name": "TG"}})
        self._check_acct_retire(root, TGONLY, "telegram", TGONLY)

    def test_channel_accounts_buzz_only(self):
        # Live buzz shape: privateKey/authTag secrets, key == agent id.
        root = self._acct_box(
            "acct-buzz",
            {"buzz": {"defaultAccount": "main-buzz",
                      "accounts": {
                          "main-buzz": {"name": "Main buzz", "privateKey": "other-key"},
                          BUZZONLY: {"name": "Buzz", "enabled": True,
                                     "privateKey": TOKEN_SENTINEL,
                                     "authTag": "tag-1"}}}},
            [{"agentId": BUZZONLY,
              "match": {"channel": "buzz", "accountId": BUZZONLY}}],
            {"main": {"name": "CEO"}, BUZZONLY: {"name": "Buzz"}})
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", BUZZONLY, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
        archived = root / "agents-retired" / BUZZONLY
        receipt_text = (archived / "retire-receipt.json").read_text()
        self.assertNotIn(TOKEN_SENTINEL, receipt_text)
        self.assertIn('"REDACTED"', receipt_text)
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertNotIn(BUZZONLY, cfg["channels"]["buzz"]["accounts"])
        self.assertIn("main-buzz", cfg["channels"]["buzz"]["accounts"])
        proc = self.run_cmd(root, "--agent", BUZZONLY, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {k: v for k, v in sha_tree(root).items()
                 if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)

    def test_channel_accounts_both_channels(self):
        root = self._acct_box(
            "acct-both",
            {"telegram": {"accounts": {BOTH: {"botToken": TOKEN_SENTINEL}}},
             "buzz": {"accounts": {BOTH: {"privateKey": TOKEN_SENTINEL}}}} ,
            [{"agentId": BOTH, "match": {"channel": "telegram", "accountId": BOTH}}],
            {"main": {"name": "CEO"}, BOTH: {"name": "Both"}})
        proc = self.run_cmd(root, "--agent", BOTH, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
        archived = root / "agents-retired" / BOTH
        receipt = json.loads((archived / "retire-receipt.json").read_text())
        got = {(r["channel"], r["accountId"])
               for r in receipt.get("channelAccountsRemoved") or []}
        self.assertEqual(got, {("telegram", BOTH), ("buzz", BOTH)})
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertEqual(cfg["channels"]["telegram"]["accounts"], {})
        self.assertEqual(cfg["channels"]["buzz"]["accounts"], {})
        proc = self.run_cmd(root, "--agent", BOTH, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertIn(BOTH, cfg["channels"]["telegram"]["accounts"])
        self.assertIn(BOTH, cfg["channels"]["buzz"]["accounts"])

    def test_channel_accounts_shared_refused_even_forced(self):
        # DECISION: shared account blocks even --force (see retire()).
        root = self._acct_box(
            "acct-shared",
            {"telegram": {"accounts": {
                "shared-acct": {"botToken": TOKEN_SENTINEL, "enabled": True}}}},
            [{"agentId": "main",
              "match": {"channel": "telegram", "accountId": "shared-acct"}},
             {"agentId": SHARED,
              "match": {"channel": "telegram", "accountId": "shared-acct"}}],
            {"main": {"name": "CEO"}, SHARED: {"name": "Shared"}})
        before = sha_tree(root)
        for args in ((), ("--force",)):
            proc = self.run_cmd(root, "--agent", SHARED, *args)
            self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
            self.assertIn("main", proc.stdout)
            self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
            self.assertEqual(sha_tree(root), before)
        self.assertFalse((root / "agents-retired").exists())

    def test_channel_accounts_wildcard_does_not_block(self):
        # Live shape: main holds telegram '*' fallback beside specific
        # accounts; a key-matched account stays a removal candidate.
        agent_id = "claudecode-gr"
        root = self._acct_box(
            "acct-wild",
            {"telegram": {"accounts": {
                "default": {"botToken": "111:other"},
                agent_id: {"botToken": TOKEN_SENTINEL, "enabled": True}}}},
            [{"agentId": "main",
              "match": {"channel": "telegram", "accountId": "*"}},
             {"agentId": "main",
              "match": {"channel": "telegram"}}],
            {"main": {"name": "CEO"}, agent_id: {"name": "GR"}})
        proc = self.run_cmd(root, "--agent", agent_id, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        self.assertNotIn(agent_id, cfg["channels"]["telegram"]["accounts"])
        self.assertIn("default", cfg["channels"]["telegram"]["accounts"])
        self.assertIn("main", cfg["agents"]["entries"])

    def test_channel_accounts_list_no_id_row(self):
        # P3W-1: list row with agentId, no accountId/id. Keyed by index in
        # discovery; drop must match by index fallback or row survives.
        agent_id = "noid-agent"
        root = self._acct_box(
            "acct-list-noid",
            {"telegram": {"accounts": [
                {"agentId": agent_id, "botToken": TOKEN_SENTINEL, "enabled": True},
                {"accountId": "default", "botToken": "111:other"},
            ]}},
            [],
            {"main": {"name": "CEO"}, agent_id: {"name": "NoID"}})
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", agent_id)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(sha_tree(root), before)
        proc = self.run_cmd(root, "--agent", agent_id, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
        archived = root / "agents-retired" / agent_id
        receipt = json.loads((archived / "retire-receipt.json").read_text())
        self.assertNotIn(TOKEN_SENTINEL, (archived / "retire-receipt.json").read_text())
        removed = receipt.get("channelAccountsRemoved") or []
        self.assertEqual(len(removed), 1, receipt)
        self.assertEqual(removed[0]["channel"], "telegram")
        self.assertTrue(removed[0]["isList"])
        for suffix in ("", ".bak", ".last-good"):
            text = pathlib.Path(str(root / "openclaw.json") + suffix).read_text()
            self.assertNotIn(TOKEN_SENTINEL, text, suffix)
            cfg = json.loads(text)
            rows = cfg["channels"]["telegram"]["accounts"]
            self.assertEqual(len(rows), 1, suffix)
            self.assertEqual(rows[0].get("accountId"), "default", suffix)
        proc = self.run_cmd(root, "--agent", agent_id, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = json.loads((root / "openclaw.json").read_text())
        rows = cfg["channels"]["telegram"]["accounts"]
        self.assertEqual(rows[0].get("agentId"), agent_id)
        self.assertEqual(rows[0].get("botToken"), TOKEN_SENTINEL)
        after = {k: v for k, v in sha_tree(root).items()
                 if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)

    def test_channel_accounts_default_account_refused_even_forced(self):
        # P3W-2: candidate == channels.<ch>.defaultAccount blocks even --force
        # (generalized #4507 guard). Nothing changes, no agents-retired.
        agent_id = "dd-agent"
        root = self._acct_box(
            "acct-default",
            {"telegram": {"defaultAccount": agent_id, "accounts": {
                agent_id: {"botToken": TOKEN_SENTINEL, "enabled": True},
                "default": {"botToken": "111:other"}}}},
            [{"agentId": agent_id,
              "match": {"channel": "telegram", "accountId": agent_id}}],
            {"main": {"name": "CEO"}, agent_id: {"name": "DD"}})
        before = sha_tree(root)
        for args in ((), ("--force",)):
            proc = self.run_cmd(root, "--agent", agent_id, *args)
            self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
            self.assertIn("defaultAccount", proc.stdout)
            self.assertNotIn(TOKEN_SENTINEL, proc.stdout + proc.stderr)
            self.assertEqual(sha_tree(root), before)
        self.assertFalse((root / "agents-retired").exists())

    def test_channel_accounts_undo_restores_position(self):
        # P3W-3: undo reinserts at original index for dict (middle) and
        # list (head) shapes, so round-trip is byte-for-byte.
        dict_agent = "mid-agent"
        root = self._acct_box(
            "acct-pos-dict",
            {"telegram": {"accounts": {
                "default": {"botToken": "111:other"},
                dict_agent: {"botToken": TOKEN_SENTINEL, "enabled": True},
                "tail": {"botToken": "222:tail"}}}},
            [{"agentId": dict_agent,
              "match": {"channel": "telegram", "accountId": dict_agent}}],
            {"main": {"name": "CEO"}, dict_agent: {"name": "Mid"}})
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", dict_agent, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_cmd(root, "--agent", dict_agent, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {k: v for k, v in sha_tree(root).items()
                 if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)

        list_agent = "list-agent"
        root = self._acct_box(
            "acct-pos-list",
            {"telegram": {"accounts": [
                {"accountId": list_agent, "agentId": list_agent,
                 "botToken": TOKEN_SENTINEL},
                {"accountId": "default", "botToken": "111:other"},
            ]}},
            [],
            {"main": {"name": "CEO"}, list_agent: {"name": "List"}})
        before = sha_tree(root)
        proc = self.run_cmd(root, "--agent", list_agent, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_cmd(root, "--agent", list_agent, "--undo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {k: v for k, v in sha_tree(root).items()
                 if not k.startswith("agents-retired/")}
        self.assertEqual(after, before)
    def test_move_is_rename_source_absent(self):
        root = self.fresh("move")
        before = sha_tree(root / "agents" / CLEAN)
        gwbin, _roster, _calls = self.gw_dir("move")
        proc = self.run_cmd(root, "--agent", CLEAN, gw=gwbin)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((root / "agents" / CLEAN).exists())
        self.assertEqual({k: sha_tree(root / "agents-retired" / CLEAN)[k] for k in before}, before)

    def test_dedupe_newer_source_wins(self):
        root = self.fresh("dup-src")
        src, dest = self._duplicate(root, CLEAN, "source")
        proc = self.run_cmd(root, "--agent", CLEAN, "--dedupe-agents-retired")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(src.exists())
        self.assertEqual((dest / "MEMORY.md").read_text(), "NEW SOURCE\n")
        self.assertEqual((dest / "extra.txt").read_text(), "source only\n")
        self.assertEqual((dest / "destonly.txt").read_text(), "dest only\n")
        receipt = json.loads((dest / "retire-receipt.json").read_text())
        self.assertIn("MEMORY.md", receipt["dedupe"]["keptNewerFromSource"])
        self.assertIn("extra.txt", receipt["dedupe"]["movedIn"])
        self.assertIn("sessions/s1.json", receipt["dedupe"]["identical"])

    def test_dedupe_newer_dest_kept(self):
        root = self.fresh("dup-dest")
        src, dest = self._duplicate(root, CLEAN, "dest")
        proc = self.run_cmd(root, "--agent", CLEAN, "--dedupe-agents-retired")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(src.exists())
        self.assertEqual((dest / "MEMORY.md").read_text(), "NEW DEST\n")
        receipt = json.loads((dest / "retire-receipt.json").read_text())
        self.assertIn("MEMORY.md", receipt["dedupe"]["keptNewerFromDest"])

    def test_dedupe_identical_and_via_retire(self):
        root = self.fresh("dup-same")
        src, dest = self._duplicate(root, CLEAN, "same")
        proc = self.run_cmd(root, "--agent", CLEAN)  # retire invocation dedupes
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(src.exists(), proc.stdout)
        receipt = json.loads((dest / "retire-receipt.json").read_text())
        self.assertIn("MEMORY.md", receipt["dedupe"]["identical"])
        self.assertTrue(receipt["dedupe"]["sourceRemoved"])

    def test_dedupe_sweep_no_agent(self):
        root = self.fresh("dup-sweep")
        src, dest = self._duplicate(root, CLEAN, "source")
        proc = self.run_cmd(root, "--dedupe-agents-retired")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(src.exists())
        self.assertEqual((dest / "MEMORY.md").read_text(), "NEW SOURCE\n")

    def test_no_auto_path_guard(self):
        # Lane checkout: REPO is this tree on a head run; on a base-proof copy
        # (script beside test, outside the tree) fall back to the converter /
        # updater named in the docstring paths of this file's directory tree
        # only when the lane tree exists.
        updater_p = REPO / "update-skills.sh"
        converter_p = REPO / "23-ai-workforce-blueprint/scripts/core-company-convert.py"
        if not (updater_p.is_file() and converter_p.is_file()):
            self.skipTest("lane tree not beside this test copy")
        updater = updater_p.read_text(errors="replace")
        converter = converter_p.read_text(errors="replace")
        self.assertNotIn("retire-agent", updater)
        self.assertNotIn("retire-agent", converter)


if __name__ == "__main__":
    unittest.main(verbosity=2)
