#!/usr/bin/env python3
"""FINAL C11: converter must wait for gateway readiness during a restart.

Row C11 (FLEET-READY-REPO-FIXES item 10, rerun3 item 5, rerun4 item 3):
converter lists agents while the roll's own Docker restart (and any
config-write reload mid-run) is in progress, so the gateway is
unreadable and the convert fails ``gateway list unreadable after 300s
wait`` rc=4 having folded nobody. M1 (#4396) fixed the Docker
stderr-poisons-JSON read path only.

Fix under test (on top of the M1 _run hunk, carried here): bounded
``_wait_gateway_ready`` at the converter gateway-read entry. Ready =
health call succeeds OR agents list parses (either proves answering,
probed each round). Waited BEFORE the first list (proofs, pre-fold
readable wait, session reads) and BEFORE relists after restart points
(failed-delete confirmation relist, rollback proof). Budget reuses the
G5 constants ``OC_CONVERT_GATEWAY_WAIT_SECONDS`` (default 300) /
``OC_CONVERT_GATEWAY_WAIT_INTERVAL`` (default 5). Never-ready fails
honestly named after the budget; never folds blind, never infinite.

Cases (stub gateway unreadable for the first N list/health calls =
restart window, then readable; run with fast-clock env budgets):
  restart_then_ready  health+list unreadable for first polls, then
                      readable: convert still reaches consolidated.
  never_ready         gateway never readable: bounded honest fail rc=4
                      with the gateway-wait reason, well under timeout.
  ready_immediately   gateway readable from the first call: consolidated
                      (no spurious wait regression).
  restart_at_sessions sessions list alone unreadable at fold time (agent
                      was active 5 min ago, sessions unreadable during
                      the restart): the session read waits for readiness
                      first, then defers that one agent retire-pending
                      instead of folding it blind on an empty read.
  sessions_never_ready  sessions never readable within budget: every
                      candidate stays retire-pending kept, named reason,
                      never consolidated rc0. Transient-readable case
                      above still defers busy alone then proceeds.

Run: python3 -I tests/unit/canary-c11-gateway-ready-wait.test.py
"""
from __future__ import annotations
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree  # noqa: E402

RETRY = ('openclaw: Retrying with "/data/.openclaw/tools/cli-node/tools/'
         'node-v26.13.0/bin/node" (cached OpenClaw runtime; '
         'recommended security patch).')

STUB = r"""#!%(python)s
import json, os, sys
ROOT = os.environ["STUB_BOX"]
CFG = os.path.join(ROOT, "openclaw.json")
JOBS = os.environ.get("STUB_JOBS") or ""
RETRY = %(retry)r
sys.stderr.write(RETRY + "\n")
def load(p):
    with open(p) as h: return json.load(h)
def save(p, v):
    tmp = p + ".tmp"
    with open(tmp, "w") as h: json.dump(v, h, indent=2)
    os.replace(tmp, p)
def recv_count(key):
    path = os.path.join(ROOT, key)
    try:
        with open(path) as h: cnt = int(h.read() or 0)
    except Exception: cnt = 0
    cnt += 1
    with open(path, "w") as h: h.write(str(cnt))
    return cnt
def during_restart():
    n = int(os.environ.get("STUB_RESTART_FAILS") or 0)
    return recv_count(".gwcount") <= n
def apply_delete(agent):
    cfg = load(CFG)
    entries = (cfg.get("agents") or {}).get("entries") or {}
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
        if during_restart():
            sys.stderr.write("OpenClaw took too long to respond\n"); raise SystemExit(1)
        print("{'ok': true}"); raise SystemExit(0)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            sys.stderr.write("Gateway call failed: invalid agents.delete params: must have required property 'agentId'\n"); raise SystemExit(1)
        if during_restart():
            sys.stderr.write("OpenClaw took too long to respond\n"); raise SystemExit(1)
        apply_delete(params.get("agentId")); print("deleted"); raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>"); raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    if during_restart():
        sys.stderr.write("OpenClaw took too long to respond\n"); raise SystemExit(1)
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows})); raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    if os.environ.get("STUB_SESSIONS_FAILS"):
        # Sessions-only restart window: health+list already readable,
        # sessions unreadable for the first N sessions calls, then the
        # real (busy-agent) rows. A read taken inside the window must
        # wait for readiness, never settle as empty/unreadable.
        if recv_count(".gwsesscount") <= int(os.environ.get("STUB_SESSIONS_FAILS") or 0):
            sys.stderr.write("OpenClaw took too long to respond\n"); raise SystemExit(1)
    print(os.environ.get("STUB_SESSIONS") or "[]"); raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId>"); raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    if os.environ.get("OPENCLAW_STATE_DIR") != ROOT:
        sys.stderr.write("no jobs file\n"); raise SystemExit(2)
    jobs = load(JOBS) if JOBS and os.path.isfile(JOBS) else None
    if jobs is None:
        sys.stderr.write("no jobs file\n"); raise SystemExit(2)
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None})); raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3:
    job_id = args[2]
    if "--agent" not in args: print("no agent flag"); raise SystemExit(2)
    head = args[args.index("--agent") + 1]
    jobs = load(JOBS)
    for job in jobs:
        if str(job.get("id") or job.get("name")) == job_id:
            job["agent"] = head; save(JOBS, jobs); print("edited"); raise SystemExit(0)
    print("job not found"); raise SystemExit(1)
print("unsupported"); raise SystemExit(2)
"""

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]


def write_json(p, v):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, indent=2), encoding="utf-8")


class C11GatewayReadyWait(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-c11-"))
        cls.stub = cls.tmp / "bin"; cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB.replace("%(python)s", sys.executable).replace("%(retry)r", repr(RETRY)), encoding="utf-8")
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
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for k in ("STUB_RESTART_FAILS", "STUB_SESSIONS", "STUB_SESSIONS_FAILS", "OPENCLAW_STATE_DIR",
                  "OPENCLAW_HOME", "OPENCLAW_CONFIG_PATH",
                  "OC_CONVERT_GATEWAY_WAIT_SECONDS",
                  "OC_CONVERT_GATEWAY_WAIT_INTERVAL",
                  "OC_CONVERT_DELETE_TIMEOUT",
                  "OC_CONVERT_DELETE_POLL_SECONDS",
                  "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(k, None)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root),
                               "--apply", "--phase", "convert"],
                              capture_output=True, text=True, timeout=300, env=env)

    def test_restart_window_then_ready_converts(self):
        # Gateway unreadable (health+list+delete+sessions) for the first
        # 12 gateway calls = roll Docker restart in progress. The G5
        # readable wait alone starts listing at once; C11 waits for
        # readiness (health OR list) before the first list and before
        # relists, within a fast-clock budget, then converts.
        root = self.fresh("restart")
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                    "STUB_RESTART_FAILS": "12",
                                    "OC_CONVERT_GATEWAY_WAIT_SECONDS": "30",
                                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)

    def test_never_ready_fails_honestly_bounded(self):
        root = self.fresh("never")
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                    "STUB_RESTART_FAILS": "99999",
                                    "OC_CONVERT_GATEWAY_WAIT_SECONDS": "3",
                                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        out = proc.stdout + proc.stderr
        self.assertIn("gateway list unreadable after 3s wait", out)
        self.assertIn("added=0", out)
        self.assertIn("retired=0", out)

    def test_restart_at_sessions_waits_then_defers_busy_agent(self):
        # Headline asymmetry: health+list readable from the first call,
        # sessions unreadable for the first 3 sessions calls (restart
        # window ends mid-fold). dept-video was active 5 min ago.
        # Without a readiness wait at the sessions entry the fold reads
        # None -> empty -> folds the busy agent blind. With C11 the
        # read waits, sees the busy row, defers dept-video alone
        # (retire-pending rc=3), folds every other agent.
        import datetime
        root = self.fresh("sessrestart")
        now = datetime.datetime.now(datetime.timezone.utc)
        busy = (now - datetime.timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        sessions = [{"agentId": "dept-video", "updatedAt": busy}]
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                    "STUB_RESTART_FAILS": "0",
                                    "STUB_SESSIONS_FAILS": "3",
                                    "STUB_SESSIONS": json.dumps(sessions),
                                    "OC_CONVERT_GATEWAY_WAIT_SECONDS": "30",
                                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        entries = (cfg.get("agents") or {}).get("entries") or {}
        self.assertIn("dept-video", entries, proc.stdout + proc.stderr)

    def test_sessions_never_ready_keeps_busy_dept_named(self):
        # QC C11-FIX1 adversarial: sessions unreadable for whole budget
        # (STUB_SESSIONS_FAILS=99999, 3s budget). Old code mapped None
        # to empty set -> folded dept-video blind rc0 consolidated.
        # Fixed: _active_recently returns (all, unreadable=True);
        # _fold_one returns retire-pending named sessions unreadable,
        # dept-video kept, never consolidated.
        import datetime
        root = self.fresh("sessnever")
        now = datetime.datetime.now(datetime.timezone.utc)
        busy = (now - datetime.timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        sessions = [{"agentId": "dept-video", "updatedAt": busy}]
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                    "STUB_RESTART_FAILS": "0",
                                    "STUB_SESSIONS_FAILS": "99999",
                                    "STUB_SESSIONS": json.dumps(sessions),
                                    "OC_CONVERT_GATEWAY_WAIT_SECONDS": "3",
                                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 3, out)
        self.assertIn("STATUS=retire-pending", proc.stdout)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        self.assertIn("sessions unreadable", out)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        entries = (cfg.get("agents") or {}).get("entries") or {}
        self.assertIn("dept-video", entries, out)

    def test_ready_immediately_converts(self):
        root = self.fresh("ready")
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                    "STUB_RESTART_FAILS": "0",
                                    "OC_CONVERT_GATEWAY_WAIT_SECONDS": "30",
                                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
