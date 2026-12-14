#!/usr/bin/env python3
"""CANARY R6 M1: gateway list unreadable after 300s wait (Monique Docker).

Roll-5 (openclaw-jdbv, oc-monique-tucker): core-company-convert.py ended
STATUS=failed rc=4, live=54 expected=26, reason "gateway list unreadable
after 300s wait". Eight minutes later `openclaw agents list` answered in
8s — the gateway was healthy; the read path was broken.

Root cause (repo-proven against the live container):
- `openclaw agents list --json` prints the JSON body to STDOUT and the
  line `openclaw: Retrying with "<cached runtime>" (cached OpenClaw
  runtime; ...)` to STDERR on every invocation.
- `_run` merged stderr into stdout, so `_gateway_agents()`'s
  `json.loads(out)` raised on the merged text and returned None on every
  poll. `_wait_gateway_readable` burned the full 300s budget and the
  convert aborted having folded nobody. Same merged-stderr parse broke
  `_cron_list` (jobs unread) and `_session_last_activity`.

Fix: `_run` returns stdout verbatim; stderr joins the text only when the
command failed or stdout is empty, so JSON callers parse clean bodies
and text/error callers keep their diagnostics. The bounded wait is
preserved: a genuinely silent gateway still fails honestly named after
GATEWAY_WAIT_SECONDS.

Cases:
  retryline  stub prints the cached-runtime retry line to stderr on every
             call (agents list included); convert reaches consolidated.
  silent     stub prints nothing readable on agents list; convert fails
             rc=4 with the gateway-wait reason after the shortened budget
             (honest named fail, never infinite, never blind fold).

Run: python3 -I tests/unit/canary-r6-m1-gateway-list.test.py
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
        print("{'ok': true}"); raise SystemExit(0)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            sys.stderr.write("Gateway call failed: invalid agents.delete params: must have required property 'agentId'\n"); raise SystemExit(1)
        apply_delete(params.get("agentId")); print("deleted"); raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>"); raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    if os.environ.get("STUB_SILENT_LIST") == "1":
        raise SystemExit(0)
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows})); raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print(os.environ.get("STUB_SESSIONS") or "[]"); raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId>"); raise SystemExit(0)
if args[:2] == ["cron", "list"] and "--help" in args:
    print("usage: openclaw cron list --json --all"); raise SystemExit(0)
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


class M1GatewayList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r6-m1-"))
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
        for k in ("STUB_SILENT_LIST", "OPENCLAW_STATE_DIR", "OPENCLAW_HOME",
                  "OPENCLAW_CONFIG_PATH", "OC_CONVERT_GATEWAY_WAIT_SECONDS",
                  "OC_CONVERT_GATEWAY_WAIT_INTERVAL"):
            env.pop(k, None)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root),
                               "--apply", "--phase", "convert"],
                              capture_output=True, text=True, timeout=600, env=env)

    def test_retry_line_on_stderr_still_consolidates(self):
        root = self.fresh("retryline")
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root)})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)

    def test_silent_gateway_fails_honestly_named(self):
        root = self.fresh("silent")
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                    "STUB_SILENT_LIST": "1",
                                    "OC_CONVERT_GATEWAY_WAIT_SECONDS": "3",
                                    "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("gateway list unreadable after 3s wait", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
