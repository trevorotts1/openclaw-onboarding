#!/usr/bin/env python3
"""Z24: interruption, rollback and second-pass evidence (seam resolution on
current main: Z07 fail-closed semantics kept, Z24 identity/journal layered).

Locks the behaviours Z24 adds on scripts/ready-check.py:
  B1  a saved stage carries pins + a stable snapshot_id, and a retry keeps the
      FIRST baseline rather than replacing it;
  B3  a read CC body must carry this box's identity, and supplied journal
      samples must be 200 of this box with no gap over 300s;
  B4  two distinct completed passes on identical pins; a reused file, a stale
      ordering, a changed pin set or a changed roster/plugin state is named.

Updated to current-main APIs: the F4 fixture (CC db, heads, kept agents),
Z07 mandatory proofs (gateway url, downtime, openclaw stub, pass1/pass2) are
supplied by verify_full(); CC identity/journal proof is supplied per test.
Run: python3 -I tests/unit/z24-interruption-and-double-pass.test.py
"""
import http.server, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "ready-check.py"
TEN = ["creative-media","customer-success","finance-legal","leadership-planning","marketing-growth",
       "operations-delivery","personal-assistance","quality-reliability","sales-partnerships","technology-automation"]
HEADS = ["dept-%s" % d for d in TEN] + ["dept-general-task"]
KEPT3 = ["dept-presentations", "dept-podcast", "dept-master-orchestrator"]
DESK = "dept-rescue-rangers"

def build(root: Path):
    (root / "workspace" / "departments").mkdir(parents=True)
    agents = {"main": {"name": "CEO"}, "remote-rescue": {"name": "Remote"}}
    for h in HEADS: agents[h] = {"name": "Head Of X"}
    agents["dept-daily-briefings"] = {"name": "Head Of Daily"}
    agents["custom-retired-one"] = {"name": "Retired One"}
    agents["custom-retired-two"] = {"name": "Retired Two"}
    for k in KEPT3: agents[k] = {"name": k}
    agents[DESK] = {"name": "Rescue Desk"}
    for aid, e in agents.items():
        ws = root / "agents" / aid / "workspace"; ws.mkdir(parents=True)
        (ws / "IDENTITY.md").write_text("id %s\n" % aid); (ws / "SOUL.md").write_text("soul\n"); (ws / "MEMORY.md").write_text("mem\n")
        e["workspace"] = str(ws)
    (root / "openclaw.json").write_text(json.dumps({"agents": {"entries": agents, "list": [{"id": k} for k in agents]}}))
    (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(
        {"interviewComplete": True, "departments": [{"slug": "daily-briefings", "name": "Daily Briefings"}]}))
    (root / "workspace" / ".core-company-convert.receipt.json").write_text(json.dumps(
        {"kept": [{"id": k, "reason": "kept by name"} for k in KEPT3]
                 + [{"id": DESK, "reason": "operator rescue desk"}]}))
    dept = root / "workspace" / "departments"
    for d in TEN + ["general"]:
        f = dept / d; f.mkdir(); (f / "how-to.md").write_text("sop %s\n" % d)
        (f / "AGENTS.md").write_text("shared\n")
        mem = f / "memory"; mem.mkdir(); (mem / "MEMORY.md").write_text("real memory %s\n" % d)
    cust = dept / "daily-briefing-dept"; cust.mkdir(); (cust / "how-to.md").write_text("custom sop\n")
    # P6 live-state fixtures: tick-rewritten state under supervisor/repair-desk trees.
    sup = dept / "quality-reliability" / "OpenClaw-Maintenance" / "recovery-supervisor"
    (sup / "state").mkdir(parents=True); (sup / "state" / "supervisor-state.json").write_text('{"tick": 1}\n')
    (sup / "SUPERVISOR_CHECKPOINT.md").write_text("# checkpoint tick 1\n")
    desk = dept / "quality-reliability" / "rescue-rangers" / "repair-desk"
    (desk / "state").mkdir(parents=True); (desk / "state" / "state.json").write_text('{"tick": 1}\n')
    (desk / "PLAYBOOK.md").write_text("# Playbook\nentry RR-1\n")
    # ponytail: no daily-briefings symlink — real copies carry only daily-briefing-dept.
    cc = root.parent / "ccfixture"; cc.mkdir(exist_ok=True); db = cc / "mission-control.db"
    conn = sqlite3.connect(str(db)); conn.execute("create table sops (id text, title text)")
    conn.executemany("insert into sops values (?,?)", [("s1", "a"), ("s2", "b")]); conn.commit(); conn.close()
    (cc / ".env.local").write_text("DATABASE_PATH=%s\n" % db)
    (root / "skills").mkdir(exist_ok=True); (root / "skills" / ".command-center-state").write_text("dir=%s\n" % cc)
    bp = root / "23-ai-workforce-blueprint"; bp.mkdir(exist_ok=True)
    shutil.copy2(REPO / "23-ai-workforce-blueprint" / "department-groups.json", bp / "department-groups.json")
    return root

class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health":
            payload = json.dumps({"status": "ok", "company": {"configured": "someoneelse", "majority": "someoneelse"}}).encode()
        elif self.path == "/healthz":
            payload = b"ok"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload)
    def log_message(self, *a): pass

class Z24(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="z24-"))
        self.root = build(self.tmp / "box")
        # Z07 mandatory channels proof: stub openclaw reporting one connected channel.
        self.bin = self.tmp / "bin"; self.bin.mkdir(exist_ok=True)
        stub = self.bin / "openclaw"
        stub.write_text("#!/bin/sh\necho '{\"channels\":{\"telegram\":{\"configured\":true,\"connected\":true}}}'\n")
        stub.chmod(0o755)
        self.env = dict(os.environ, PATH="%s:/usr/bin:/bin" % self.bin)
        for k in list(self.env):
            if k.startswith(("BFR_", "READY_CHECK_")): self.env.pop(k, None)
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.gw = self.base + "/healthz"
        self.cc_url = self.base + "/api/health"
        self._passn = 0
    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)
    def run_tool(self, *a, env=None):
        r = subprocess.run([sys.executable, "-I", str(TOOL), *a], capture_output=True, text=True,
                           env=env or self.env, timeout=60)
        return r.returncode, r.stdout + r.stderr
    def snap(self, name, *extra, env=None):
        p = self.tmp / name
        rc, out = self.run_tool("snapshot", "--out", str(p), "--root", str(self.root), "--roll-id", "roll-z24", *extra, env=env)
        self.assertEqual(rc, 0, out); return p
    def verify_full(self, before, *extra, env=None):
        """Z07 mandatory proofs (updater, downtime, gateway, pass1/pass2);
        CC identity/journal proof is left to the caller. No snapshot reused."""
        args = []
        if not any(x.startswith("--updater-rc") for x in extra): args += ["--updater-rc", "0"]
        if not any(x.startswith("--downtime-seconds") for x in extra): args += ["--downtime-seconds", "0"]
        if not any(x.startswith("--health-url") for x in extra): args += ["--health-url", self.gw]
        if not any(x in ("--pass1", "--pass2") for x in extra):
            self._passn += 1
            args += ["--pass1", str(self.snap("vf-p1-%d.json" % self._passn, env=env)),
                     "--pass2", str(self.snap("vf-p2-%d.json" % self._passn, env=env))]
        return self.run_tool("verify", "--before", str(before), "--root", str(self.root), *args, *extra, env=env)
    def ok_journal(self, name="health-ok.journal"):
        j = self.tmp / name
        j.write_text("2026-12-13T10:00:00Z|%s|200|someoneelse\n" % self.cc_url)
        return j

    def test_b1_pins_and_stable_id_and_first_baseline_kept(self):
        env = dict(self.env, BFR_ONBOARDING_SHA="a" * 40, BFR_NINE_TARGET="9.9.9")
        b = self.snap("roll-before.json", env=env)
        d = json.loads(b.read_text())
        self.assertEqual(d["pins"]["onboarding_sha"], "a" * 40)
        self.assertEqual(d["pins"]["ninerouter_target"], "9.9.9")
        self.assertIsNone(d["pins"]["cc_identity"])
        self.assertEqual(len(d["snapshot_id"]), 64)
        self.assertIn("restore_source", d)
        self.assertTrue(d["restore_source"]["cc_db_path"] is None or d["restore_source"]["cc_db_path"])
        # Same box, later snapshot under another name: the FIRST baseline is
        # recorded, never replaced, and the id is stable for unchanged content.
        # Z24-D02: a retry renames the roll (roll-a1); first_baseline still names the first file.
        b2p = self.tmp / "roll-a1-before-retry.json"
        rc, out = self.run_tool("snapshot", "--out", str(b2p), "--root", str(self.root), "--roll-id", "roll-z24-a1", env=env)
        self.assertEqual(rc, 0, out)
        d2r = json.loads(b2p.read_text())
        self.assertEqual(d2r["first_baseline"]["file"], str(b))
        self.assertEqual(d2r["first_baseline"]["snapshot_id"], d["snapshot_id"])
        b2 = self.snap("roll-before-retry.json", env=env)
        d2 = json.loads(b2.read_text())
        self.assertEqual(d2["first_baseline"]["file"], str(b))
        self.assertEqual(d2["first_baseline"]["snapshot_id"], d["snapshot_id"])
        self.assertEqual(d2["snapshot_id"], d["snapshot_id"])
        # A changed box is a different id.
        (self.root / "workspace/departments/marketing-growth/how-to.md").write_text("changed\n")
        b3 = self.snap("roll-before-3.json", env=env)
        self.assertNotEqual(json.loads(b3.read_text())["snapshot_id"], d["snapshot_id"])

    def test_b3_bare_200_is_not_health_and_journal_gap_blocks(self):
        before = self.snap("before.json")
        url = self.cc_url
        rc, out = self.verify_full(before, "--cc-health-url", url)
        self.assertEqual(rc, 1, out); self.assertIn("identity not supplied", out)
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "wantedcompany")
        self.assertEqual(rc, 1, out); self.assertIn("is not this box", out)
        # Z24-D08 seam: an identity claim without continuous evidence is missing proof.
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "someoneelse")
        self.assertEqual(rc, 1, out); self.assertIn("health journal not supplied", out)
        _j0 = self.ok_journal()
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(_j0))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
        # Journal: a 301-second gap with 200s either side cannot be success.
        j = self.tmp / "health.journal"
        j.write_text("\n".join([
            "2026-12-13T10:00:00Z|%s|200|someoneelse" % url,
            "2026-12-13T10:00:30Z|%s|200|someoneelse" % url,
            "2026-12-13T10:05:31Z|%s|200|someoneelse" % url,
        ]) + "\n")
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 1, out); self.assertIn("gap 301s", out)
        # A non-200 sample and an unrelated endpoint each block too.
        j.write_text("\n".join([
            "2026-12-13T10:00:00Z|%s|200|someoneelse" % url,
            "2026-12-13T10:00:30Z|%s|000|-" % url,
        ]) + "\n")
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 1, out); self.assertIn("were not 200", out)
        j.write_text("2026-12-13T10:00:00Z|http://127.0.0.1:4000/other|200|someoneelse\n")
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 1, out); self.assertIn("no sample of this box's CC", out)
        # Control: continuous 200s of this box inside 300s is clean.
        j.write_text("\n".join([
            "2026-12-13T10:00:00Z|%s|200|someoneelse" % url,
            "2026-12-13T10:00:30Z|%s|200|someoneelse" % url,
        ]) + "\n")
        rc, out = self.verify_full(before, "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)

    def test_b4_two_distinct_passes_and_named_drift(self):
        env = dict(self.env, BFR_ONBOARDING_SHA="b" * 40)
        before = self.snap("before.json", env=env)
        p1, p2 = self.snap("p1.json", env=env), self.snap("p2.json", env=env)
        ccproof = ("--cc-health-url", self.cc_url, "--cc-identity", "someoneelse",
                   "--health-journal", str(self.ok_journal()))
        rc, out = self.verify_full(before, "--pass1", str(p1), "--pass2", str(p2), *ccproof, env=env)
        self.assertEqual(rc, 0, out); self.assertIn("IDEMPOTENT-OK", out)
        # Same file twice is repeated work, not a second pass.
        rc, out = self.verify_full(before, "--pass1", str(p1), "--pass2", str(p1), *ccproof, env=env)
        self.assertEqual(rc, 1, out); self.assertIn("pass2 is pass1", out)
        # A changed second roster is named by id and reason.
        d = json.loads(p2.read_text())
        d["hash_set"]["agents"]["ghost-agent"] = "deadbeef"
        p2.write_text(json.dumps(d))
        rc, out = self.verify_full(before, "--pass1", str(p1), "--pass2", str(p2), *ccproof, env=env)
        self.assertEqual(rc, 1, out); self.assertIn("roster changed: agents", out); self.assertIn("ghost-agent", out)
        # A different pin set between the original obligations and the passes blocks.
        env2 = dict(env, BFR_ONBOARDING_SHA="c" * 40)
        p3 = self.snap("p3.json", env=env2)
        rc, out = self.verify_full(before, "--pass1", str(p1), "--pass2", str(p3), *ccproof, env=env2)
        self.assertEqual(rc, 1, out); self.assertIn("pins differ from the original baseline", out)

if __name__ == "__main__":
    unittest.main(verbosity=2)
