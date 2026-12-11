#!/usr/bin/env python3
"""CANARY R4 G4 (rerun3 items 4+7): stale openclaw.json.bak resurrects retired agents.

Fixture uses real box shape from 2026-12-11 roll-4 logs (Monique Tucker,
openclaw-jdbv): converter folds dept-audio (pass 1) / dept-graphics (pass 2)
in gateway state; OpenClaw size-drop recovery then restores the stale
openclaw.json.bak (still listing the retired agent) over the converter's
config; gateway refuses every start: "OpenClaw agent database is unavailable
while agent dept-audio is deleted". openclaw.json.last-good stayed at the
pre-fold 384735-byte file, so the guard fired on every start.

F1 (#4380) gap: F1 finished the journal row atomically with the LIVE config
entry removal. It never touched .bak/.last-good, so a size-drop restore
after retirement resurrects the deleted agent into the live config while
its journal row is already cleared and the gateway DB row is gone.

Test 1: seed .bak/.last-good as copies of the pre-fold config (56-entry
shape incl. dept-audio). Run the real converter fold. After: retired+done
ids absent from live config AND bak AND last-good; a simulated size-drop
restore (bak copied over live) still has none of them.
Test 2: updater restart/recreate proof must be skipped while the
registry-parity refusal marker (.openclaw-registry-parity-refused, written
by _registry_parity_refuse) is present.

Run: python3 -I tests/unit/canary-r4-g4-stale-bak.test.py
"""
from __future__ import annotations

import json
import os
import shutil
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


def entry_ids(path):
    cfg = json.loads(Path(path).read_text())
    ids = {str(k).lower() for k in ((cfg.get("agents") or {}).get("entries") or {})}
    for row in ((cfg.get("agents") or {}).get("list") or []):
        if isinstance(row, dict) and row.get("id"):
            ids.add(str(row["id"]).lower())
    return ids


class R4G4StaleBak(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r4-g4-"))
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

    def test_retirement_scrubs_bak_and_last_good_size_drop_cannot_resurrect(self):
        # Rerun3 items 4+7 shape: pre-fold .bak/.last-good still list every
        # agent the converter is about to fold (dept-audio pass 1,
        # dept-graphics pass 2 on the real box).
        root = self.fresh("conv")
        live = root / "openclaw.json"
        bak = Path(str(live) + ".bak")
        last_good = Path(str(live) + ".last-good")
        shutil.copy2(live, bak)
        shutil.copy2(live, last_good)
        before = entry_ids(live)
        self.assertIn("dept-audio", before)
        self.assertIn("dept-graphics", before)

        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)

        receipt = json.loads(
            (root / "workspace" / ".core-company-convert.receipt.json").read_text())
        retired_done = {str(r["id"]).lower() for r in (receipt.get("retired") or [])
                        if r.get("done")}
        self.assertIn("dept-audio", retired_done, receipt.get("retired"))
        self.assertIn("dept-graphics", retired_done, receipt.get("retired"))

        for label, path in (("live", live), ("bak", bak), ("last-good", last_good)):
            ids = entry_ids(path)
            resurrected = sorted(ids & retired_done)
            self.assertEqual(
                resurrected, [],
                "%s still lists retired agent(s) %s -- a size-drop restore "
                "would resurrect them and the gateway would refuse to start"
                % (label, resurrected))

        # Simulate OpenClaw size-drop recovery: .bak replaces the live config.
        shutil.copy2(bak, live)
        restored = entry_ids(live)
        self.assertEqual(sorted(restored & retired_done), [],
                         "size-drop restore resurrected: %s"
                         % sorted(restored & retired_done))
        # Kept agents survive the scrub (only retired ids removed).
        self.assertIn("dept-presentations", restored)
        self.assertIn("main", restored)

    def test_updater_skips_restart_proof_while_parity_marker_present(self):
        # Extract the REAL helper verbatim (same pattern as the F1 test) and
        # prove the restart block consults it before any restart dispatch.
        text = UPDATER.read_text(encoding="utf-8")
        fn = "_oc_parity_refused_marker"
        start = text.index(fn + "() {")
        end = text.index("\n}\n", start) + 3
        helper = text[start:end]

        block = text.index('_gw_defer_restart "running inside a container')
        gate = text.index(fn + ' "$OC_JSON"')
        self.assertLess(gate, block,
                        "parity-marker gate must precede restart dispatch")

        home = self.tmp / "updater-home"
        home.mkdir(parents=True, exist_ok=True)
        root = home / ".openclaw"
        root.mkdir(parents=True, exist_ok=True)
        cfg = root / "openclaw.json"
        write_json(cfg, {"agents": {"entries": {}}})
        helpers = home / "helpers.inc"
        helpers.write_text(helper, encoding="utf-8")
        script = (
            'HOME="$1"; export HOME\n'
            'source "$2"\n'
            'if _oc_parity_refused_marker "$3"; then echo MARKER-PRESENT; '
            'else echo MARKER-ABSENT; fi\n'
        )
        env = self.env(root)
        proc = subprocess.run(
            ["bash", "-c", script, "x", str(home), str(helpers), str(cfg)],
            capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("MARKER-ABSENT", proc.stdout, proc.stdout + proc.stderr)

        (root / ".openclaw-registry-parity-refused").write_text(
            "refused_at=2026-12-11T14:26:00\nphase=post\n", encoding="utf-8")
        proc = subprocess.run(
            ["bash", "-c", script, "x", str(home), str(helpers), str(cfg)],
            capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("MARKER-PRESENT", proc.stdout, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
