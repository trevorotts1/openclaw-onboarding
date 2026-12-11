#!/usr/bin/env python3
"""CANARY R4 G5: Monique converter still fails channels + gateway unreadable.

Roll-4 item 5 (/data, live=55 expected=26 added=10 retired=0 kept=4):
  STATUS=failed reason=settings section changed: channels
  second call: gateway list unreadable ... OpenClaw took too long to respond

F5 (#4378) proof only allowed top-level telegram.defaultAccount/mediaMaxMb.
Real gateway materialization on Monique shape (repo-proven forms):
  channels.telegram = {enabled, allowFrom, groupAllowFrom, botToken}
becomes under gateway boot/restart:
  + defaultAccount, + mediaMaxMb (top), + accounts.default.{botToken,allowFrom,dmPolicy,mediaMaxMb}
  + accounts.operator.{dmPolicy,allowFrom} when configured, + streaming/network defaults
F5 proof rejected accounts.* additions and any nested default.

Also: gateway_delete polls _gateway_agents() for DELETE_POLL_SECONDS (60s)
but each _gateway_agents() call can block 30s; mid-restart every poll returns
None ("took too long") and batch fails before later agents. Fix requires
bounded wait-for-readable before proceeding in do_convert/do_retire folds.

Cases:
  nested   gateway materializes accounts.default + nested defaults mid-run:
           one run consolidates, second run no-op, channels kept.
  realedit section delete + enabled flip still fail (F5 adversarial preserved).
  gwwait   agents list unreadable for first polls then readable: fold waits
           and completes (env-shortened budgets keep test fast).
  gwtimout agents list never readable: fails honestly with gateway wait reason.

Run: python3 -I tests/unit/canary-r4-g5-monique-channels.test.py
"""
from __future__ import annotations
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree  # noqa: E402

STUB = r"""#!%(python)s
import json, os, sys
ROOT = os.environ["STUB_BOX"]
CFG = os.path.join(ROOT, "openclaw.json")
JOBS = os.environ.get("STUB_JOBS") or ""
def load(p):
    with open(p) as h: return json.load(h)
def save(p, v):
    tmp = p + ".tmp"
    with open(tmp, "w") as h: json.dump(v, h, indent=2)
    os.replace(tmp, p)
def jobs_load():
    return load(JOBS) if JOBS and os.path.isfile(JOBS) else []
def gw_fail_count():
    try:
        with open(os.path.join(ROOT, ".gwfail")) as h: return int(h.read() or 0)
    except Exception: return 0
def churn_nested():
    cfg = load(CFG)
    ch = cfg.setdefault("channels", {})
    tg = ch.setdefault("telegram", {})
    tg["defaultAccount"] = "default"
    tg["mediaMaxMb"] = 50
    accts = tg.setdefault("accounts", {})
    dflt = accts.setdefault("default", {})
    if tg.get("botToken") and not dflt.get("botToken"): dflt["botToken"] = tg["botToken"]
    if tg.get("allowFrom") and not dflt.get("allowFrom"): dflt["allowFrom"] = list(tg["allowFrom"])
    dflt.setdefault("dmPolicy", "pairing")
    dflt.setdefault("mediaMaxMb", 50)
    if "operator" in accts and isinstance(accts["operator"], dict):
        accts["operator"].setdefault("dmPolicy", "allowlist")
    tg.setdefault("streaming", {"mode": "off"})
    tg.setdefault("network", {"dnsResultOrder": "ipv4first"})
    im = ch.setdefault("imessage", {"enabled": True})
    save(CFG, cfg)
def delete_channels():
    cfg = load(CFG); cfg.pop("channels", None); save(CFG, cfg)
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
NO_DELETE = os.environ.get("STUB_NO_DELETE") == "1"
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    print("Usage: openclaw gateway call [options] <method>"); raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print("{'ok': true}"); raise SystemExit(0)
    if method == "agents.delete" and NO_DELETE:
        print(json.dumps({"ok": False, "error": {"message": "unknown method"}})); raise SystemExit(1)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            print("Gateway call failed: invalid agents.delete params: must have required property 'agentId'"); raise SystemExit(1)
        agent = params.get("agentId")
        cfg = load(CFG); entries = (cfg.get("agents") or {}).get("entries") or {}
        if agent not in entries:
            print("not found"); raise SystemExit(1)
        # Simulate mid-restart: first N delete calls fail slow, then succeed.
        failn = int(os.environ.get("STUB_GW_DELETE_FAILS") or 0)
        cntpath = os.path.join(ROOT, ".gwcallcount")
        try: cnt = int(open(cntpath).read() or 0)
        except Exception: cnt = 0
        cnt += 1
        open(cntpath, "w").write(str(cnt))
        if cnt <= failn:
            # Server-side delete completes; client only sees the timeout.
            apply_delete(agent)
            print("OpenClaw took too long to respond"); raise SystemExit(1)
        marker = os.path.join(ROOT, ".stub-churned")
        if not os.path.isfile(marker):
            with open(marker, "w") as h: h.write(agent)
            if os.environ.get("STUB_GATEWAY_NESTED") == "1": churn_nested()
            if os.environ.get("STUB_MUTATE_CHANNELS") == "1": delete_channels()
            if os.environ.get("STUB_MUTATE_CHANNELS_VALUE") == "1":
                cfg2 = load(CFG); (cfg2.get("channels") or {}).setdefault("telegram", {})["enabled"] = False; save(CFG, cfg2)
        apply_delete(agent); print("deleted"); raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>"); raise SystemExit(0)
if args[:2] == ["agents", "delete"] and len(args) >= 3:
    agent = args[2]; cfg = load(CFG); entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent not in entries: print("no such agent"); raise SystemExit(1)
    apply_delete(agent); print(json.dumps({"ok": True})); raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    failn = int(os.environ.get("STUB_GW_LIST_FAILS") or 0)
    cntpath = os.path.join(ROOT, ".gwlistcount")
    try: cnt = int(open(cntpath).read() or 0)
    except Exception: cnt = 0
    cnt += 1; open(cntpath, "w").write(str(cnt))
    if cnt <= failn:
        print("OpenClaw took too long to respond"); raise SystemExit(1)
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows})); raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print(os.environ.get("STUB_SESSIONS") or "[]"); raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId>"); raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    if os.environ.get("OPENCLAW_STATE_DIR") != ROOT:
        print("no jobs file"); raise SystemExit(2)
    jobs = load(JOBS) if JOBS and os.path.isfile(JOBS) else None
    if jobs is None: print("no jobs file"); raise SystemExit(2)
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
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]

def write_json(p, v):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, indent=2), encoding="utf-8")

class G5Monique(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r4-g5-"))
        cls.stub = cls.tmp / "bin"; cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB.replace("%(python)s", sys.executable), encoding="utf-8")
        exe.chmod(0o755)
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
    def fresh(self, name, nested_churn=False):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        # Monique shape: rich telegram (top-level token/allow) + operator account
        cfgp = Path(dst) / "openclaw.json"
        cfg = json.loads(cfgp.read_text())
        cfg["channels"] = {
            "telegram": {"enabled": True, "botToken": "111:testtoken",
                         "allowFrom": ["8399116757"], "groupAllowFrom": ["8399116757"],
                         "accounts": {"operator": {"botToken": "999:optoken", "dmPolicy": "allowlist", "allowFrom": ["5252140759"]}}},
            "imessage": {"enabled": True},
        }
        write_json(cfgp, cfg)
        return dst
    def run_conv(self, root, env_extra=None):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for k in ("STUB_GATEWAY_NESTED","STUB_MUTATE_CHANNELS","STUB_MUTATE_CHANNELS_VALUE",
                  "STUB_GW_LIST_FAILS","STUB_GW_DELETE_FAILS","STUB_NO_DELETE",
                  "OPENCLAW_STATE_DIR","OPENCLAW_HOME","OPENCLAW_CONFIG_PATH",
                  "OC_CONVERT_DELETE_TIMEOUT","OC_CONVERT_DELETE_POLL_SECONDS","OC_CONVERT_DELETE_POLL_INTERVAL",
                  "OC_CONVERT_GATEWAY_WAIT_SECONDS","OC_CONVERT_GATEWAY_WAIT_INTERVAL"):
            env.pop(k, None)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root),
                               "--apply", "--phase", "convert"],
                              capture_output=True, text=True, timeout=600, env=env)
    def assert_consolidated(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
    def test_nested_gateway_churn_consolidates(self):
        root = self.fresh("nested")
        proc = self.run_conv(root, {"STUB_GATEWAY_NESTED": "1", "OPENCLAW_STATE_DIR": str(root)})
        self.assert_consolidated(proc)
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        tg = (cfg.get("channels") or {}).get("telegram") or {}
        self.assertEqual(tg.get("defaultAccount"), "default")
        self.assertEqual((tg.get("accounts") or {}).get("default", {}).get("botToken"), "111:testtoken")
        self.assertEqual(tg.get("enabled"), True)
        proc2 = self.run_conv(root, {"STUB_GATEWAY_NESTED": "1", "OPENCLAW_STATE_DIR": str(root)})
        self.assert_consolidated(proc2)
    def test_real_channels_edit_still_fails(self):
        root = self.fresh("realdel")
        proc = self.run_conv(root, {"STUB_MUTATE_CHANNELS": "1", "OPENCLAW_STATE_DIR": str(root)})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("channels", proc.stdout + proc.stderr)
        root2 = self.fresh("realflip")
        proc2 = self.run_conv(root2, {"STUB_MUTATE_CHANNELS_VALUE": "1", "OPENCLAW_STATE_DIR": str(root2)})
        self.assertEqual(proc2.returncode, 4, proc2.stdout + proc2.stderr)
        self.assertIn("settings section changed: channels", proc2.stdout + proc2.stderr)
    def test_gateway_unreadable_then_readable_waits(self):
        root = self.fresh("gwwait")
        # Roll-4 shape: delete calls slow-fail mid-restart AND list slow-fails.
        # Unmodified converter: gateway_delete polls only DELETE_POLL_SECONDS
        # (env-shortened to 3s here to mirror the 30s-per-call burn: each
        # _gateway_agents() costs a full 30s CLI timeout on a real box, so
        # 2 polls exhaust any sane budget). Fixed converter waits bounded
        # for a readable list before/while confirming, then completes.
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                     "STUB_GW_LIST_FAILS": "3",
                                     "STUB_GW_DELETE_FAILS": "999",
                                     "OC_CONVERT_DELETE_TIMEOUT": "2",
                                     "OC_CONVERT_DELETE_POLL_SECONDS": "3",
                                     "OC_CONVERT_DELETE_POLL_INTERVAL": "0.2",
                                     "OC_CONVERT_GATEWAY_WAIT_SECONDS": "30"})
        self.assert_consolidated(proc)
    def test_gateway_never_readable_fails_honestly(self):
        root = self.fresh("gwnever")
        proc = self.run_conv(root, {"OPENCLAW_STATE_DIR": str(root),
                                     "STUB_GW_LIST_FAILS": "9999",
                                     "STUB_GW_DELETE_FAILS": "9999",
                                     "OC_CONVERT_DELETE_TIMEOUT": "2",
                                     "OC_CONVERT_DELETE_POLL_SECONDS": "2",
                                     "OC_CONVERT_DELETE_POLL_INTERVAL": "0.2",
                                     "OC_CONVERT_GATEWAY_WAIT_SECONDS": "3",
                                     "OC_CONVERT_GATEWAY_WAIT_INTERVAL": "0.2"})
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = proc.stdout + proc.stderr
        self.assertTrue("gateway" in out.lower(), out)

if __name__ == "__main__":
    unittest.main(verbosity=2)
