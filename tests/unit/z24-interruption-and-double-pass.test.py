#!/usr/bin/env python3
"""Z24: interruption, rollback and second-pass evidence.

Locks the four new behaviours on scripts/ready-check.py:
  B1  a saved stage carries pins + a stable snapshot_id, and a retry keeps the
      FIRST baseline rather than replacing it;
  B3  a bare 200 is not health: the CC body must carry this box's identity, and
      continuous samples must be 200 with no gap over 300s;
  B4  two distinct completed passes on identical pins; a reused file, a stale
      ordering, a changed pin set or a changed roster/plugin state is named.

Run: python3 -I tests/unit/z24-interruption-and-double-pass.test.py
"""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "ready-check.py"
TEN = ["creative-media","customer-success","finance-legal","leadership-planning","marketing-growth",
       "operations-delivery","personal-assistance","quality-reliability","sales-partnerships","technology-automation"]
HEADS = ["dept-%s" % d for d in TEN] + ["dept-general-task"]


def build(root: Path):
    (root / "workspace" / "departments").mkdir(parents=True)
    agents = {"main": {"name": "CEO"}}
    for h in HEADS: agents[h] = {"name": "Head"}
    for aid in agents:
        ws = root / "agents" / aid / "workspace"; ws.mkdir(parents=True)
        for n in ("IDENTITY.md", "SOUL.md", "MEMORY.md"): (ws / n).write_text("%s\n" % n)
        agents[aid]["workspace"] = str(ws)
    (root / "openclaw.json").write_text(json.dumps({"agents": {"entries": agents, "list": [{"id": k} for k in agents]}}))
    (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps({"interviewComplete": True, "departments": []}))
    dept = root / "workspace" / "departments"
    for d in TEN + ["general"]:
        f = dept / d; f.mkdir(); (f / "how-to.md").write_text("sop %s\n" % d)
        mem = f / "memory"; mem.mkdir(); (mem / "MEMORY.md").write_text("memory %s\n" % d)
    bp = root / "23-ai-workforce-blueprint"; bp.mkdir()
    import shutil as _sh
    _sh.copy2(REPO / "23-ai-workforce-blueprint" / "department-groups.json", bp / "department-groups.json")
    return root


class Z24(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="z24-"))
        self.root = build(self.tmp / "box")
        self.env = dict(os.environ, PATH="/usr/bin:/bin")
        for k in ("BFR_ONBOARDING_SHA", "READY_CHECK_CC_IDENTITY", "READY_CHECK_HEALTH_JOURNAL"):
            self.env.pop(k, None)
    def tearDown(self):
        import shutil; shutil.rmtree(self.tmp, ignore_errors=True)
    def run_tool(self, *a, env=None):
        r = subprocess.run([sys.executable, "-I", str(TOOL), *a], capture_output=True, text=True,
                           env=env or self.env, timeout=60)
        return r.returncode, r.stdout + r.stderr
    def snap(self, name, *extra, env=None):
        p = self.tmp / name
        rc, out = self.run_tool("snapshot", "--out", str(p), "--root", str(self.root), "--roll-id", "roll-z24", *extra, env=env)
        self.assertEqual(rc, 0, out); return p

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
        import http.server, threading
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"status": "ok", "company": {"configured": "someoneelse", "majority": "someoneelse"}}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *a): pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/api/health" % srv.server_address[1]
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url)
        self.assertEqual(rc, 1, out); self.assertIn("identity not supplied", out)
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "wantedcompany")
        self.assertEqual(rc, 1, out); self.assertIn("is not this box", out)
        # Z24-D08: cc-url without a journal is missing evidence, not a warn-only pass.
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "someoneelse")
        self.assertEqual(rc, 1, out); self.assertIn("health journal not supplied", out)
        _j0 = self.tmp / "health-ok.journal"
        _j0.write_text("2026-12-13T10:00:00Z|%s|200|someoneelse\n" % url)
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(_j0))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
        # Journal: a 301-second gap with 200s either side cannot be success.
        j = self.tmp / "health.journal"
        j.write_text("\n".join([
            "2026-12-13T10:00:00Z|%s|200|someoneelse" % url,
            "2026-12-13T10:00:30Z|%s|200|someoneelse" % url,
            "2026-12-13T10:05:31Z|%s|200|someoneelse" % url,
        ]) + "\n")
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 1, out); self.assertIn("gap 301s", out)
        # A non-200 sample and an unrelated endpoint each block too.
        j.write_text("\n".join([
            "2026-12-13T10:00:00Z|%s|200|someoneelse" % url,
            "2026-12-13T10:00:30Z|%s|000|-" % url,
        ]) + "\n")
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 1, out); self.assertIn("were not 200", out)
        j.write_text("2026-12-13T10:00:00Z|http://127.0.0.1:4000/other|200|someoneelse\n")
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 1, out); self.assertIn("no sample of this box's CC", out)
        # Control: continuous 200s of this box inside 300s is clean.
        j.write_text("\n".join([
            "2026-12-13T10:00:00Z|%s|200|someoneelse" % url,
            "2026-12-13T10:00:30Z|%s|200|someoneelse" % url,
        ]) + "\n")
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--cc-health-url", url, "--cc-identity", "someoneelse", "--health-journal", str(j))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)

    def test_b4_two_distinct_passes_and_named_drift(self):
        env = dict(self.env, BFR_ONBOARDING_SHA="b" * 40)
        before = self.snap("before.json", env=env)
        p1, p2 = self.snap("p1.json", env=env), self.snap("p2.json", env=env)
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--pass1", str(p1), "--pass2", str(p2), env=env)
        self.assertEqual(rc, 0, out); self.assertIn("IDEMPOTENT-OK", out)
        # Same file twice is repeated work, not a second pass.
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--pass1", str(p1), "--pass2", str(p1), env=env)
        self.assertEqual(rc, 1, out); self.assertIn("pass2 is pass1", out)
        # A changed second roster is named by id and reason.
        d = json.loads(p2.read_text())
        d["hash_set"]["agents"]["ghost-agent"] = "deadbeef"
        p2.write_text(json.dumps(d))
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--pass1", str(p1), "--pass2", str(p2), env=env)
        self.assertEqual(rc, 1, out); self.assertIn("roster changed: agents", out); self.assertIn("ghost-agent", out)
        # A different pin set between the original obligations and the passes blocks.
        env2 = dict(env, BFR_ONBOARDING_SHA="c" * 40)
        p3 = self.snap("p3.json", env=env2)
        rc, out = self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0",
                                "--pass1", str(p1), "--pass2", str(p3), env=env2)
        self.assertEqual(rc, 1, out); self.assertIn("pins differ from the original baseline", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
