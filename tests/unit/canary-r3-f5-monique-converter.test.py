#!/usr/bin/env python3
"""CANARY R3 F5: Monique Docker /data layout — channels churn, cron unread, added growth.

Reproduces CANARY-RERUN-PROBLEMS-20261210 item 6 (still live on current main
per CANARY-RERUN2 item 5 / Monique pass logs: 65 agents, never consolidated):

  * first convert call STATUS=failed rc=4 "settings section changed: channels"
    (live=55 expected=65 shape) — the gateway rewrites the channels section
    during the same run, and the item-9 proof compares the live file against
    the stale before-copy, then restores the before-bytes over the gateway's
    write;
  * second call STATUS=retire-pending rc=3 "scheduled jobs unread" — the
    converter's ``openclaw cron list --json`` runs without the box's
    OPENCLAW_STATE_DIR / OPENCLAW_CONFIG_PATH, so on a /data box it reads the
    wrong (empty) state dir;
  * the ``added`` counter grows every run (10, then 20, then 30) because a
    failed settings proof restores the before-config (heads unregistered)
    while the receipt keeps their ``added`` rows, so the next run registers
    and records them again.

Shape: the shipped fixture box (test_wfc_core09_convert.build_tree, 24-agent
ten-department layout) run as a /data box — OPENCLAW_STATE_DIR / HOME pointed
at the box root — with an extended stub (modeled on
test_canary_convert_finish.STUB) that:

  * STUB_GATEWAY_CHANNELS=1: on the first agents.delete of a run, rewrites
    channels.telegram in openclaw.json (adds the account the gateway
    materializes at boot: defaultAccount + mediaMaxMb), exactly the churn
    the gateway performs while the converter runs;
  * STUB_MUTATE_CHANNELS=1: on the first agents.delete, deletes the whole
    channels section (a real user/operator edit) — must still fail closed;
  * cron list succeeds ONLY when OPENCLAW_STATE_DIR == STUB_BOX (the /data
    layout: the CLI resolves its state per box), else rc=2 — the Monique
    "scheduled jobs unread" condition. With STUB_CRON_DB=1 the CLI fails
    outright and the jobs live in <root>/state/openclaw.sqlite
    (cron_jobs table), which the converter must fall back to.

Cases:
  channels   gateway channels churn mid-run: one run consolidates, live
             channels survive byte-for-byte, second run is a no-op and the
             added counter does not grow.
  realedit   a real channels edit mid-run still fails the settings proof.
  cron       cron list needs OPENCLAW_STATE_DIR (set by the converter from
             the box root): one run consolidates.
  crondb     CLI cron list dead, jobs in the state sqlite: one run
             consolidates.
  dup        receipt pre-seeded with duplicate added rows (the Monique
             10/20/30 shape): a run dedupes them and registers nothing new.

Run: python3 -I tests/unit/canary-r3-f5-monique-converter.test.py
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

sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree  # noqa: E402

STUB = r"""#!%(python)s
import json, os, sqlite3, sys
ROOT = os.environ["STUB_BOX"]
CFG = os.path.join(ROOT, "openclaw.json")
JOBS = os.environ.get("STUB_JOBS") or ""

def load(path):
    with open(path) as h:
        return json.load(h)

def save(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w") as h:
        json.dump(value, h, indent=2)
    os.replace(tmp, path)

def db_jobs():
    db = os.path.join(ROOT, "state", "openclaw.sqlite")
    if not os.path.isfile(db):
        return None
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    try:
        rows = con.execute("select job_json from cron_jobs order by sort_order").fetchall()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return [json.loads(r[0]) for r in rows]

def cron_ok_env():
    # /data layout: the CLI resolves its store from OPENCLAW_STATE_DIR.
    return os.environ.get("OPENCLAW_STATE_DIR") == ROOT

def churn_channels():
    # The gateway materializes its telegram account defaults into
    # openclaw.json while the converter runs (Monique 2026-12-10/11).
    cfg = load(CFG)
    tg = (cfg.get("channels") or {}).setdefault("telegram", {})
    tg["defaultAccount"] = "default"
    tg["mediaMaxMb"] = 50
    save(CFG, cfg)

def delete_channels():
    cfg = load(CFG)
    cfg.pop("channels", None)
    save(CFG, cfg)

def apply_delete(agent):
    cfg = load(CFG)
    entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent in entries:
        del entries[agent]
        cfg["bindings"] = [b for b in (cfg.get("bindings") or [])
                           if str(b.get("agentId") or "") != agent]
        save(CFG, cfg)
    if JOBS and os.path.isfile(JOBS):
        jobs = load(JOBS)
        jobs = [j for j in jobs if str(j.get("agent") or j.get("agentId") or "") != agent]
        save(JOBS, jobs)

args = sys.argv[1:]
NO_DELETE = os.environ.get("STUB_NO_DELETE") == "1"
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    print("Usage: openclaw gateway call [options] <method>")
    raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print("{'ok': true}")
        raise SystemExit(0)
    if method == "agents.delete" and NO_DELETE:
        print(json.dumps({"ok": False, "error": {"message": "unknown method: agents.delete"}}))
        raise SystemExit(1)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            print("Gateway call failed: invalid agents.delete params: must have required property 'agentId'")
            raise SystemExit(1)
        agent = params.get("agentId")
        cfg = load(CFG)
        entries = (cfg.get("agents") or {}).get("entries") or {}
        if agent not in entries:
            print("not found")
            raise SystemExit(1)
        marker = os.path.join(ROOT, ".stub-churned")
        if not os.path.isfile(marker):
            with open(marker, "w") as h:
                h.write(agent)
            if os.environ.get("STUB_GATEWAY_CHANNELS") == "1":
                churn_channels()
            if os.environ.get("STUB_MUTATE_CHANNELS") == "1":
                delete_channels()
            if os.environ.get("STUB_MUTATE_CHANNELS_VALUE") == "1":
                cfg = load(CFG)
                (cfg.get("channels") or {}).setdefault("telegram", {})["enabled"] = False
                save(CFG, cfg)
        apply_delete(agent)
        print("deleted")
        raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>\n  --force  --json")
    raise SystemExit(0)
if args[:2] == ["agents", "delete"] and len(args) >= 3:
    agent = args[2]
    cfg = load(CFG)
    entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent not in entries:
        print("no such agent")
        raise SystemExit(1)
    apply_delete(agent)
    print(json.dumps({"ok": True, "agentId": agent}))
    raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows}))
    raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print(os.environ.get("STUB_SESSIONS") or "[]")
    raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId> [--cron ...]")
    raise SystemExit(0)
if args[:2] == ["cron", "list"] and "--help" in args:
    print("usage: openclaw cron list --json --all"); raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    if os.environ.get("STUB_CRON_DB") == "1":
        # The CLI cannot read the store at all on this box.
        print("cron store unavailable")
        raise SystemExit(2)
    if not cron_ok_env():
        # Wrong state dir (the converter did not point the CLI at this box):
        # the /data store is invisible from here.
        print("no jobs file")
        raise SystemExit(2)
    jobs = db_jobs() if os.environ.get("STUB_USE_DB") == "1" else (load(JOBS) if JOBS and os.path.isfile(JOBS) else None)
    if jobs is None:
        print("no jobs file")
        raise SystemExit(2)
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None}))
    raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3:
    job_id = args[2]
    if "--agent" not in args:
        print("no agent flag")
        raise SystemExit(2)
    head = args[args.index("--agent") + 1]
    if os.environ.get("STUB_CRON_DB") == "1":
        db = os.path.join(ROOT, "state", "openclaw.sqlite")
        con = sqlite3.connect(db)
        try:
            rows = con.execute("select job_id, job_json from cron_jobs").fetchall()
            for jid, blob in rows:
                job = json.loads(blob)
                if str(job.get("id") or job.get("name")) == job_id:
                    job["agent"] = head
                    con.execute("update cron_jobs set job_json=? where job_id=?",
                                (json.dumps(job), jid))
                    con.commit()
                    print("edited")
                    raise SystemExit(0)
        finally:
            con.close()
        print("job not found")
        raise SystemExit(1)
    if not cron_ok_env():
        print("no jobs file")
        raise SystemExit(2)
    jobs = load(JOBS)
    for job in jobs:
        if str(job.get("id") or job.get("name")) == job_id:
            job["agent"] = head
            save(JOBS, jobs)
            print("edited")
            raise SystemExit(0)
    print("job not found")
    raise SystemExit(1)
print("unsupported")
raise SystemExit(2)
"""

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def seed_cron_db(root, jobs):
    db = Path(root) / "state" / "openclaw.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    con.execute(
        "create table cron_jobs (store_key text not null, job_id text not null,"
        " declaration_key text, owner_agent_id text, name text not null,"
        " description text, enabled integer not null, agent_id text,"
        " payload_kind text not null, job_json text not null,"
        " state_json text not null default '{}', runtime_updated_at_ms integer,"
        " schedule_identity text, sort_order integer not null default 0,"
        " updated_at integer not null)")
    for i, job in enumerate(jobs):
        con.execute(
            "insert into cron_jobs values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("main", str(job.get("id") or job.get("name")), None,
             str(job.get("agent") or ""), str(job.get("name") or ""), None, 1,
             str(job.get("agent") or ""), "agentTurn", json.dumps(job), "{}",
             None, None, i, 0))
    con.commit()
    con.close()


class MoniqueConverter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r3-f5-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB.replace("%(python)s", sys.executable), encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root, env_extra=None):
        env = dict(os.environ)
        # /data shape: HOME is the box parent; OPENCLAW_STATE_DIR deliberately
        # unset — resolving it from the box root is the converter's job.
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_GATEWAY_CHANNELS",
                    "STUB_MUTATE_CHANNELS", "STUB_MUTATE_CHANNELS_VALUE",
                    "STUB_CRON_DB", "STUB_USE_DB",
                    "OPENCLAW_STATE_DIR", "OPENCLAW_HOME", "OPENCLAW_CONFIG_PATH",
                    "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                    "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(key, None)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def assert_consolidated(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)

    def test_gateway_channels_churn_consolidates_and_keeps_channels(self):
        root = self.fresh("channels")
        # State dir preset: isolates the channels proof (the cron cases below
        # leave it unset, which is the Monique condition).
        proc = self.run_conv(root, {"STUB_GATEWAY_CHANNELS": "1",
                                     "OPENCLAW_STATE_DIR": str(root)})
        self.assert_consolidated(proc)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        tg = (cfg.get("channels") or {}).get("telegram") or {}
        self.assertEqual(tg.get("defaultAccount"), "default",
                         "the gateway's own channels write was rolled back")
        self.assertEqual(tg.get("mediaMaxMb"), 50)
        self.assertEqual(tg.get("enabled"), True, "client channels setting lost")
        added_first = len(self.receipt(root).get("added") or [])
        self.assertGreater(added_first, 0)
        proc2 = self.run_conv(root, {"STUB_GATEWAY_CHANNELS": "1",
                                      "OPENCLAW_STATE_DIR": str(root)})
        self.assert_consolidated(proc2)
        self.assertEqual(len(self.receipt(root).get("added") or []), added_first,
                         "second run grew the added counter")

    def test_real_channels_edit_still_fails(self):
        root = self.fresh("realedit")
        proc = self.run_conv(root, {"STUB_MUTATE_CHANNELS": "1",
                                     "OPENCLAW_STATE_DIR": str(root)})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("STATUS=failed", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("channels", proc.stdout + proc.stderr)
        # A changed existing value is a real edit too, not gateway churn.
        root2 = self.fresh("realedit2")
        proc2 = self.run_conv(root2, {"STUB_MUTATE_CHANNELS_VALUE": "1",
                                       "OPENCLAW_STATE_DIR": str(root2)})
        self.assertEqual(proc2.returncode, 4, proc2.stdout + proc2.stderr)
        self.assertIn("settings section changed: channels",
                      proc2.stdout + proc2.stderr)

    def test_cron_reads_box_state_dir(self):
        root = self.fresh("cron")
        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        self.assertNotIn("scheduled jobs unread", proc.stdout + proc.stderr)

    def test_cron_falls_back_to_state_db(self):
        root = self.fresh("crondb")
        seed_cron_db(root, CANONICAL_JOBS)
        proc = self.run_conv(root, {"STUB_CRON_DB": "1"})
        self.assert_consolidated(proc)
        self.assertNotIn("scheduled jobs unread", proc.stdout + proc.stderr)
        con = sqlite3.connect(str(Path(root) / "state" / "openclaw.sqlite"))
        rows = con.execute("select job_json from cron_jobs").fetchall()
        con.close()
        owners = {json.loads(r[0]).get("id"): json.loads(r[0]).get("agent") for r in rows}
        self.assertEqual(owners.get("j1"), "dept-creative-media")

    def test_duplicate_added_rows_dedupe_without_new_registrations(self):
        root = self.fresh("dup")
        # The Monique shape: three runs each recorded the same 10 heads.
        rec = root / "workspace" / ".core-company-convert.receipt.json"
        rec.parent.mkdir(parents=True, exist_ok=True)
        row = {"id": "dept-creative-media",
               "entry": {"name": "Creative Media",
                         "workspace": str(root / "workspace" / "departments" / "creative-media"),
                         "agentDir": str(root / "agents" / "dept-creative-media")}}
        write_json(rec, {"version": 1, "phase": "convert", "completed": False,
                         "added": [dict(row), dict(row), dict(row)], "retired": []})
        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        ids = [r.get("id") for r in self.receipt(root).get("added") or []]
        self.assertEqual(len(ids), len(set(ids)),
                         "added still carries duplicates: %r" % (ids,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
