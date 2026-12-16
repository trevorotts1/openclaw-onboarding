"""Tests for zhc_welcome: gate, once-only, messages, naming flow, write-back, dry-run.

A fake `openclaw` (OPENCLAW_BIN) records every call; a fake Command Center
(http.server) records every request incl. the Host header. No client is messaged.
"""
import io, json, os, stat, sys, tempfile, threading, unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zhc_welcome as z  # noqa: E402

FAKE = """#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
open(d + "/calls.log", "a").write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ["agent", "--agent"]:
    open(d + "/prompts.log", "a").write(sys.stdin.read() + "\\n====\\n")
    sys.exit(1 if os.path.exists(d + "/fail-send") else 0)
if sys.argv[1:3] == ["agents", "list"]:
    names = json.load(open(d + "/names.json"))
    print(json.dumps([{"id": k, "name": v} for k, v in names.items()]))
if sys.argv[1:3] == ["config", "set"]:
    path, val = sys.argv[3], json.loads(sys.argv[4])
    import re
    cfg = json.load(open(os.environ["OC_CFG"]))
    aid = (path.split(".")[2] if path.startswith("agents.entries.")
           else cfg["agents"]["list"][int(re.search(r"\\[(\\d+)\\]", path).group(1))]["id"])
    names = json.load(open(d + "/names.json")); names[aid] = val
    json.dump(names, open(d + "/names.json", "w"))
"""


class Hand(BaseHTTPRequestHandler):
    log = []

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        Hand.log.append((self.command, self.path, self.headers.get("Host"), self.rfile.read(n).decode()))
        body = json.dumps([{"id": "cc-%s" % i, "openclaw_agent_id": i} for i in
                           ("main", "dept-creative-media")]).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    do_GET = do_PATCH = _go

    def log_message(self, *a):
        pass


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "oc"; (self.root / "workspace").mkdir(parents=True)
        self.fake = self.tmp / "fake"; self.fake.mkdir()
        exe = self.fake / "openclaw"; exe.write_text(FAKE); exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        names = {"main": "CEO / Master Orchestrator"}
        agents = [{"id": "main", "name": names["main"], "workspace": str(self.tmp / "ws-main")}]
        for slug, label, _ in z.HEADS:
            aid = z.HEAD_AGENT[slug]; names[aid] = "Head Of " + label
            agents.append({"id": aid, "name": names[aid], "workspace": str(self.tmp / ("ws-" + slug))})
        (self.fake / "names.json").write_text(json.dumps(names))
        (self.root / "openclaw.json").write_text(json.dumps({"agents": {"list": agents}}))
        for a in agents:
            Path(a["workspace"]).mkdir(); (Path(a["workspace"]) / "IDENTITY.md").write_text("# old\n<!-- X -->\nbody\n")
        self.finish()
        Hand.log = []
        self.srv = HTTPServer(("127.0.0.1", 0), Hand)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.env = mock.patch.dict(os.environ, {
            "OPENCLAW_BIN": str(exe), "FAKE_DIR": str(self.fake),
            "OC_CFG": str(self.root / "openclaw.json"), "MISSION_CONTROL_URL": "http://127.0.0.1:%d" % self.srv.server_port, "MC_API_TOKEN": "t"})
        self.env.start()
        # a box whose registry has no loopback entry: the PATCH must carry the registered Host
        envf = self.tmp / "env.local"
        envf.write_text('MC_TENANT_REGISTRY_JSON={"acme.example.com":{"kind":"self"}}\n'
                        'MC_TENANT_PUBLIC_URL=https://acme.example.com\n')
        self.p = mock.patch.object(z, "DEFAULT_ENV_PATHS", (str(envf),)); self.p.start()

    def tearDown(self):
        self.p.stop(); self.env.stop(); self.srv.shutdown()

    def finish(self, **over):
        (self.root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"rosterModel": "core-v1", "coreCompanyPhase": "retired", **over}))
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"completed": True}))

    def run_cmd(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = z.main(["--root", str(self.root), *args])
        return rc, buf.getvalue()

    def calls(self, kind):
        p = self.fake / "calls.log"
        rows = [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
        return [r for r in rows if r[:1] == [kind] or r[:2] == [kind, "agent"]]

    # gate
    def test_gate_needs_marker_phase_and_finished_receipt(self):
        self.assertEqual(self.run_cmd("gate")[0], 0)
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(json.dumps({"completed": False}))
        self.assertEqual(self.run_cmd("gate")[0], 3)
        self.finish(rosterModel="old"); self.assertEqual(self.run_cmd("gate")[0], 3)
        self.finish(coreCompanyPhase="added"); self.assertEqual(self.run_cmd("gate")[0], 3)
        self.finish()
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"completed": True, "step_failures": {"x": 1}}))
        self.assertEqual(self.run_cmd("gate")[0], 3)

    def test_partial_convert_sends_nothing(self):
        self.finish(coreCompanyPhase="added")
        self.run_cmd("start")
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse(z.state_path(self.root).exists())

    # dry-run
    def test_dry_run_prints_everything_sends_nothing(self):
        rc, out = self.run_cmd("start", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn(z.ASSETS["video_url"], out); self.assertIn(z.ASSETS["doc_url"], out)
        self.assertEqual(out.count("[message "), 13)  # welcome + CEO + 11 heads
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse(z.state_path(self.root).exists())

    # message text
    def test_messages_are_short_and_plain(self):
        for t in [z.welcome_text()] + [z.question_text({"kind": "head", "label": l, "blurb": b}) for _s, l, b in z.HEADS]:
            self.assertLess(len(t), 600)
            self.assertLess(max(len(w) for w in t.split() if not w.startswith('http')), 60)  # urls only are long
        self.assertEqual(len(z.HEADS), 11)

    # once-only
    def test_sends_once_then_never_again(self):
        self.run_cmd("start")
        self.assertEqual(len(self.calls("agent")), 2)  # welcome, then the CEO question
        self.assertEqual(z.load_state(self.root)["status"], "asking")
        self.run_cmd("start"); self.run_cmd("start")
        self.assertEqual(len(self.calls("agent")), 2)

    def test_failed_send_retries_but_never_double_sends(self):
        (self.fake / "fail-send").write_text("x")
        self.assertEqual(self.run_cmd("start")[0], 1)
        self.assertEqual(z.load_state(self.root)["status"], "pending-send")
        (self.fake / "fail-send").unlink()
        self.run_cmd("start"); self.run_cmd("start")
        sent = [r for r in self.calls("agent")]
        self.assertEqual(len(sent), 3)  # 1 failed attempt + welcome + question, then marker holds

    def test_lock_blocks_a_concurrent_run(self):
        lock = z.take_lock(self.root); self.assertIsNotNone(lock)
        self.run_cmd("start"); self.assertEqual(self.calls("agent"), [])

    # naming flow
    def test_flow_ceo_first_skip_keeps_standard_name(self):
        self.run_cmd("start")
        _, out = self.run_cmd("answer", "--text", "Queenie")
        self.assertIn("Queenie, CEO / Master Orchestrator", out)
        self.assertIn("Leadership & Planning", out)  # one question at a time, in order
        _, out = self.run_cmd("answer", "--text", "skip")
        self.assertIn("keeping the standard name", out)
        self.assertIn("Marketing & Growth", out)
        st = z.load_state(self.root)
        self.assertTrue(st["answers"]["dept-leadership-planning"]["skipped"])
        self.assertEqual(self.names()["dept-leadership-planning"], "Head Of Leadership & Planning")

    def test_bad_name_reasks_and_full_run_finishes(self):
        self.run_cmd("start")
        _, out = self.run_cmd("answer", "--text", "!!!")
        self.assertIn("could not use", out); self.assertEqual(z.load_state(self.root)["index"], 0)
        for _ in range(12):
            _, out = self.run_cmd("answer", "--text", "skip")
        self.assertIn("All done", out); self.assertEqual(z.load_state(self.root)["status"], "done")
        self.assertEqual(self.run_cmd("next")[1].strip(), "DONE")

    def test_existing_client_names_are_not_asked_again(self):
        names = self.names(); names["main"] = "Queenie, CEO / Master Orchestrator"
        (self.fake / "names.json").write_text(json.dumps(names))
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["list"][0]["name"] = names["main"]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        _, items = z.build_plan(self.root)
        self.assertEqual(len(items), 11); self.assertNotEqual(items[0]["kind"], "ceo")

    # write-back
    def names(self):
        return json.loads((self.fake / "names.json").read_text())

    def test_write_back_identity_config_and_cc_with_registered_host(self):
        self.run_cmd("start")
        self.run_cmd("answer", "--text", "Queenie")
        for _ in range(4): self.run_cmd("answer", "--text", "skip")
        self.run_cmd("answer", "--text", "Mark")  # 5th head = Creative & Media
        ident = (self.tmp / "ws-creative-media" / "IDENTITY.md").read_text()
        self.assertTrue(ident.startswith("# Mark, Head of Creative & Media\n"))
        self.assertIn("body", ident)  # only line 1 changed
        self.assertTrue((self.tmp / "ws-main" / "IDENTITY.md").read_text().startswith("# Queenie, CEO / Master Orchestrator\n"))
        self.assertEqual(self.names()["dept-creative-media"], "Mark, Head of Creative & Media")
        sid = [c for c in self.calls("agents")]
        self.assertTrue(any(c[1] == "set-identity" and "Mark, Head of Creative & Media" in c for c in sid))
        patches = [r for r in Hand.log if r[0] == "PATCH"]
        self.assertEqual([p[1] for p in patches], ["/api/agents/cc-main", "/api/agents/cc-dept-creative-media"])
        self.assertTrue(all(p[2] == "acme.example.com" for p in Hand.log))  # never bare localhost
        self.assertEqual(json.loads(patches[1][3]), {"name": "Mark, Head of Creative & Media"})
        self.assertTrue(z.load_state(self.root)["answers"]["dept-creative-media"]["command_center"])

    def test_cc_failure_does_not_undo_local_writes(self):
        self.srv.shutdown(); self.srv.server_close()
        self.run_cmd("start"); self.run_cmd("answer", "--text", "Queenie")
        a = z.load_state(self.root)["answers"]["main"]
        self.assertTrue(a["identity_md"]); self.assertFalse(a["command_center"])


if __name__ == "__main__":
    unittest.main()
