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
    body = sys.stdin.read()
    open(d + "/prompts.log", "a").write(body + "\\n====\\n")
    if os.path.exists(d + "/fail-text"):
        print("Delivering to telegram requires target <chatId>")
    if os.path.exists(d + "/fail-question") and "what name do you want for me" in body:
        sys.exit(1)
    sys.exit(1 if os.path.exists(d + "/fail-send") else 0)
if sys.argv[1:3] == ["agents", "list"]:
    names = json.load(open(d + "/names.json"))
    print(json.dumps([{"id": k, "name": v} for k, v in names.items()]))
if sys.argv[1:3] == ["config", "set"]:
    if os.path.exists(d + "/fail-config"):
        sys.exit(1)
    path, val = sys.argv[3], json.loads(sys.argv[4])
    import re
    cfg = json.load(open(os.environ["OC_CFG"]))
    aid = (path.split(".")[2] if path.startswith("agents.entries.")
           else cfg["agents"]["list"][int(re.search(r"\\[(\\d+)\\]", path).group(1))]["id"])
    names = json.load(open(d + "/names.json")); names[aid] = val
    json.dump(names, open(d + "/names.json", "w"))
"""


OPERATOR = sorted(z.OPERATOR_CHAT_IDS)[0]  # read from resolve-owner-chat.sh, never copied here
OPERATOR_B = [i for i in sorted(z.OPERATOR_CHAT_IDS) if i != OPERATOR][0]  # a second operator chat (e.g. a team member's own)
OWNER = "1234500001"  # made-up owner chat


def write_tg(root, **extra):
    """Give the test box a Telegram block with an explicit owner chat (OPERATOR, OWNER)."""
    cfg = json.loads((Path(root) / "openclaw.json").read_text())
    cfg["channels"] = {"telegram": {"botToken": "999999:abc", "allowFrom": extra.pop("allow", [OPERATOR, OWNER])}}
    cfg.update(extra)
    (Path(root) / "openclaw.json").write_text(json.dumps(cfg))


class Hand(BaseHTTPRequestHandler):
    log = []

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        Hand.log.append((self.command, self.path, self.headers.get("Host"), self.rfile.read(n).decode()))
        # real shapes: CEO card has openclaw_agent_id; reconciler head cards have id == registered id, link null
        body = json.dumps([{"id": "cc-main", "openclaw_agent_id": "main"},
                           {"id": "dept-creative-media", "openclaw_agent_id": None}]).encode()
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
        write_tg(self.root)  # default: a box with an explicit Telegram owner chat (the app chat is never a delivery target)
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
            json.dumps({"rosterModel": "core-v1", "coreCompanyPhase": "retired",
                        "interviewComplete": True, **over}))
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"completed": True, "finished_phase": "convert"}))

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
            json.dumps({"completed": True, "finished_phase": "convert", "step_failures": {"x": 1}}))
        self.assertEqual(self.run_cmd("gate")[0], 3)

    def test_partial_convert_sends_nothing(self):
        self.finish(coreCompanyPhase="added")
        self.run_cmd("start")
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse(z.state_path(self.root).exists())

    def test_gate_refuses_when_interview_not_complete(self):
        # C1: a finished convert without the interview must not introduce a team or ask names.
        for val in ({"interviewComplete": False}, {"interviewComplete": "true"}):
            self.finish(**val)
            rc, out = self.run_cmd("gate")
            self.assertEqual(rc, 3, val)
            self.assertIn("interview not complete", out)
            self.run_cmd("start")
        self.finish()
        self.assertEqual(self.run_cmd("gate")[0], 0)
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse(z.state_path(self.root).exists())

    def test_settings_proof_failure_is_a_warning_not_a_block(self):
        # C2: the converter records it, finishes, and tells the operator; it must not block the welcome.
        self.finish()
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(json.dumps(
            {"completed": True, "finished_phase": "convert",
             "settings_proof_failure": "settings changed an agent outside the plan: prompt-writer"}))
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 0)
        self.assertIn("warning: convert settings proof failure: settings changed an agent outside the plan", out)
        self.assertEqual(self.run_cmd("start")[0], 0)
        self.assertEqual(len(self.calls("agent")), 2)
        for field in ("pending", "step_failures"):
            (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(json.dumps(
                {"completed": True, "finished_phase": "convert", field: {"x": 1}}))
            self.assertEqual(self.run_cmd("gate")[0], 3, field)

    def write_welcome_state(self, st):
        (self.root / "workspace" / z.STATE_NAME).write_text(json.dumps(st))

    def test_gate_refuses_once_the_welcome_was_already_sent(self):
        # C2: a finished convert whose welcome marker shows message 1 went out (Dr. Trina Coleman's box, Dec 22).
        self.finish()
        self.assertEqual(self.run_cmd("gate")[0], 0)  # control: no state file -> eligible
        self.write_welcome_state({"status": "asking", "sent_at": 1797900000, "queue": [], "index": 0})
        self.assertEqual(z.gate(self.root), (False, "already-sent: asking"))
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3); self.assertIn("already-sent: asking", out); self.assertIn("not-eligible", out)
        self.assertEqual(z.any_gate(self.root), (False, "already-sent: asking", False))
        self.write_welcome_state({"status": "done", "sent_at": 1797900000})
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3); self.assertIn("already-sent: done", out)
        self.write_welcome_state({"sent_at": 1797900000})  # defensive: sent_at with no status
        self.assertEqual(z.gate(self.root), (False, "already-sent: sent"))
        self.write_welcome_state({"status": "pending-send", "failed_at": 1797900000})  # send failed: retry still eligible
        self.assertEqual(self.run_cmd("gate")[0], 0)

    def test_operator_hold_stops_the_update_gate_and_the_env_switch_stops_start_itself(self):
        # C3: zhcWelcomeHold in build state holds the update gate (the built gate: test_zhc_welcome_built).
        self.finish(zhcWelcomeHold="interview not started")
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3)
        self.assertIn("held: interview not started", out)
        self.run_cmd("start")
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse(z.state_path(self.root).exists())
        # OC_ZHC_WELCOME=0 is honoured by start itself, not only by the two shell callers.
        self.finish()
        with mock.patch.dict(os.environ, {"OC_ZHC_WELCOME": "0"}):
            self.assertEqual(self.run_cmd("start")[0], 0)
            self.assertEqual(self.run_cmd("start", "--dry-run")[0], 0)
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse(z.state_path(self.root).exists())

    def test_both_shell_callers_skip_on_bfr_roll_tag(self):
        # C4: a fleet roll never messages a client: BFR_ROLL_TAG=x must skip before python3 is invoked.
        import subprocess
        tmp = self.tmp / "c4"; tmp.mkdir()
        (tmp / "workspace").mkdir(); (tmp / "skill").mkdir()
        zw = tmp / "shared-utils" / "zhc_welcome"; zw.mkdir(parents=True)
        (zw / "zhc_welcome.py").write_text("open(%r, 'a').write('INVOKED\\n')\n" % str(tmp / "invoked"))
        us = tmp / "c4-update.sh"
        us.write_text(self.shell_fn("update-skills.sh", "oc_zhc_welcome_step") + "\n"
                      '_oc_copy_mode() { return 1; }\nSKILLS_DIR=%s\n_oc_root_dir() { printf %%s "$SKILLS_DIR"; }\n'
                      'oc_zhc_welcome_step; echo rc=$?\n' % z.shlex.quote(str(tmp)))
        rc_ = tmp / "c4-closeout.sh"
        rc_.write_text(self.shell_fn("37-zhc-closeout/scripts/run-closeout.sh", "zhc_welcome_step") + "\n"
                       'SKILL_DIR=%s; OC_ROOT=%s; STATE_FILE="$OC_ROOT/workspace/.workforce-build-state.json"; LOG_FILE=%s\n'
                       'log() { :; }\nzhc_welcome_step; echo rc=$?\n'
                       % (z.shlex.quote(str(tmp / "skill")), z.shlex.quote(str(tmp)), z.shlex.quote(str(tmp / "log"))))  # $SKILL_DIR/../shared-utils resolves to tmp/shared-utils
        base = {k: v for k, v in os.environ.items() if k not in ("BFR_ROLL_TAG", "OC_ZHC_WELCOME")}
        for script in (us, rc_):
            for env in ({"BFR_ROLL_TAG": "x"}, {"OC_ZHC_WELCOME": "0"}):
                out = subprocess.run(["bash", str(script)], env={**base, **env}, capture_output=True, text=True)
                self.assertEqual(out.stdout.strip(), "rc=0", (script.name, env, out.stderr[-300:]))
        self.assertFalse((tmp / "invoked").exists(), "python3 was invoked under BFR_ROLL_TAG or OC_ZHC_WELCOME=0")
        # control: with neither set the step does reach python3 (the guard is the env check, not a broken harness)
        for script in (us, rc_):
            out = subprocess.run(["bash", str(script)], env=base, capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), "rc=0", out.stderr[-300:])
        self.assertEqual((tmp / "invoked").read_text().count("INVOKED"), 2)

    def shell_fn(self, rel, name):
        src = (Path(__file__).resolve().parents[2] / rel).read_text(encoding="utf-8")
        start = src.index("\n%s() {" % name) + 1
        end = src.index("\n}\n", start) + 3
        return src[start:end]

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

    def test_planner_given_names_are_kept_and_never_asked_again(self):
        for n in ("Head Of Marketing & Growth - Tom", "CEO / Master Orchestrator - Queenie",
                  "Mark, Head of Creative & Media", "Queenie, CEO / Master Orchestrator"):
            self.assertFalse(z.is_default_name(n, "x"), n)
        for n in ("", "main", "CEO / Master Orchestrator", "Head Of Marketing & Growth", "General Task"):
            self.assertTrue(z.is_default_name(n, "x"), n)
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["list"][0]["name"] = "CEO / Master Orchestrator - Queenie"
        cfg["agents"]["list"][2]["name"] = "Head Of Marketing & Growth - Tom"
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        _, items = z.build_plan(self.root)
        ids = [i["id"] for i in items]
        self.assertEqual(len(items), 10)
        self.assertNotIn("main", ids); self.assertNotIn("dept-marketing-growth", ids)

    # CEO resolution
    def orch_box(self):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["list"].insert(0, {"id": "dept-master-orchestrator", "name": "CEO / Master Orchestrator"})
        cfg["bindings"] = [{"agentId": "dept-master-orchestrator", "match": {"channel": "telegram"}}]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        return cfg

    def test_ceo_is_the_owner_bound_agent_not_main(self):
        cfg = self.orch_box()
        with mock.patch.object(z, "ROSTER_DIRS", ()):
            self.assertEqual(z.resolve_ceo(cfg), "dept-master-orchestrator")  # local walk
        self.assertEqual(z.resolve_ceo({"agents": {"list": [{"id": "main"}]}}), "main")
        rd = self.tmp / "roster"; rd.mkdir()
        (rd / "core_roster.py").write_text(
            "def resolve_ceo_id(config, live=None):\n    return 'dept-master-orchestrator'\n")
        with mock.patch.object(z, "ROSTER_DIRS", (rd,)):  # the shipped planner wins when present
            self.assertEqual(z.resolve_ceo({"agents": cfg["agents"]}), "dept-master-orchestrator")
        (rd / "core_roster.py").write_text("def resolve_ceo_id(config, live=None):\n    return 'ghost'\n")
        with mock.patch.object(z, "ROSTER_DIRS", (rd,)):
            self.assertEqual(z.resolve_ceo(cfg), "")  # a planner answer that is not live is not used

    # delivery route
    def tg(self, **extra):
        write_tg(self.root, **extra)

    def agent_argv(self):
        return [c for c in self.calls("agent")]

    def test_real_operator_binding_never_picks_the_operator_account(self):
        # shape written by scripts/configure-operator-telegram.sh: a peer-less main/operator binding
        self.tg(bindings=[{"agentId": "main", "match": {"channel": "telegram", "accountId": "operator"}}])
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OWNER, ""))
        self.run_cmd("start")
        for argv in self.agent_argv():
            self.assertNotIn("--reply-account", argv)

    def test_account_whose_allowfrom_lacks_the_owner_is_skipped(self):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        self.tg(bindings=[{"agentId": "main", "match": {"channel": "telegram", "accountId": "rescue"}}])
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["channels"]["telegram"]["accounts"] = {"rescue": {"allowFrom": [OPERATOR]}}
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        self.assertEqual(z.owner_route(self.root, "main")[2], "")

    def test_telegram_box_delivers_with_explicit_channel_and_chat(self):
        self.tg(bindings=[{"agentId": "main", "match": {"channel": "telegram", "accountId": "owner"}}])
        self.run_cmd("start")
        for argv in self.agent_argv():
            self.assertEqual(argv[:3], ["agent", "--agent", "main"])
            self.assertIn("--deliver", argv)
            self.assertEqual(argv[argv.index("--reply-channel") + 1], "telegram")
            self.assertEqual(argv[argv.index("--reply-to") + 1], OWNER)  # operator chat skipped
            self.assertEqual(argv[argv.index("--reply-account") + 1], "owner")
            self.assertEqual(argv[argv.index("--session-key") + 1], "agent:main:main")

    def test_app_chat_box_never_sends_and_gate_refuses(self):
        # U5: the app chat is never a delivery target. No Telegram owner chat -> the gate is
        # not-eligible and start refuses before deliver: no agent turn, no sent marker.
        self.tg(allow=[OPERATOR])  # only an operator chat: not an owner target
        self.assertEqual(z.owner_route(self.root, "main"), ("app", "", ""))
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3); self.assertIn("owner chat unresolved", out)
        rc, out = self.run_cmd("start")
        self.assertNotEqual(rc, 0); self.assertIn("owner chat unresolved", out)
        self.assertEqual(self.agent_argv(), [])
        self.assertFalse(z.state_path(self.root).exists())  # no sent marker, no pending-send
        self.assertFalse(z.deliver(self.root, "main", "hi"))  # deliver itself refuses the app chat
        self.assertEqual(self.agent_argv(), [])
        cfg = json.loads((self.root / "openclaw.json").read_text())
        del cfg["channels"]  # no telegram block at all
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        self.assertEqual(self.run_cmd("gate")[0], 3)
        self.assertEqual(self.run_cmd("start")[0], 1)
        self.assertEqual(self.agent_argv(), [])
        self.assertFalse(z.state_path(self.root).exists())

    def test_gate_is_a_receipt_verdict_owner_chat_refusal_lives_in_any_gate(self):
        # U5 fix: gate()/gate_built() judge receipt+build state only (the converter's finished-receipt
        # control calls gate() on a box with no resolvable owner chat); the owner-chat refusal is
        # enforced by any_gate (the CLI gate/start path) and by deliver().
        self.tg(allow=[OPERATOR])  # no resolvable owner chat
        self.assertEqual(z.gate(self.root), (True, "convert finished"))
        self.assertEqual(z.any_gate(self.root), (False, z.OWNER_CHAT_UNRESOLVED, False))
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3); self.assertIn("owner chat unresolved", out)
        rc, out = self.run_cmd("start")
        self.assertNotEqual(rc, 0); self.assertIn("owner chat unresolved", out)
        self.assertEqual(self.agent_argv(), [])
        self.assertFalse(z.state_path(self.root).exists())

    def test_a_send_that_reports_no_target_is_not_a_sent_welcome(self):
        self.tg()
        (self.fake / "fail-text").write_text("x")
        self.assertEqual(self.run_cmd("start")[0], 1)
        self.assertEqual(z.load_state(self.root)["status"], "pending-send")

    def test_explicit_operator_pin_is_honoured(self):
        # U5: a team member who owns her own box (her id is in the operator list) must be able to
        # pin her own chat. An explicit pin bypasses the operator filter; allowFrom operator ids stay rejected.
        self.tg(allow=[OPERATOR, OPERATOR_B])
        self.assertEqual(z.owner_route(self.root, "main"), ("app", "", ""))  # no pin: operator allowFrom ids rejected
        with mock.patch.dict(os.environ, {"OPENCLAW_OWNER_CHAT_ID": OPERATOR_B}):
            self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OPERATOR_B, ""))
            self.assertEqual(self.run_cmd("gate")[0], 0)
            rc, out = self.run_cmd("start", "--dry-run")
            self.assertIn("telegram %s" % OPERATOR_B, out)
            self.assertNotIn("unresolved", out)
        # the --chat flag is the same explicit pin; it wins over the env var for this process only
        self.tg(allow=[OPERATOR])
        with mock.patch.dict(os.environ, {"OPENCLAW_OWNER_CHAT_ID": OPERATOR}):
            self.assertEqual(self.run_cmd("gate", "--chat", OPERATOR_B)[0], 0)
            rc, out = self.run_cmd("start", "--dry-run", "--chat", OPERATOR_B)
            self.assertIn("telegram %s" % OPERATOR_B, out)
        self.assertNotEqual(self.run_cmd("gate", "--chat", "12")[0], 0)  # a junk pin is no pin
        self.assertEqual(self.run_cmd("gate")[0], 3)  # the env pin was for that call only
        self.assertEqual(self.agent_argv(), [])
        self.assertFalse(z.state_path(self.root).exists())
        # a real send with the env pin goes to the pinned operator chat and marks it sent
        self.tg(allow=[OPERATOR, OPERATOR_B])
        with mock.patch.dict(os.environ, {"OPENCLAW_OWNER_CHAT_ID": OPERATOR_B}):
            self.assertEqual(self.run_cmd("start")[0], 0)
        self.assertEqual(len(self.agent_argv()), 2)
        for argv in self.agent_argv():
            self.assertEqual(argv[argv.index("--reply-to") + 1], OPERATOR_B)
        self.assertEqual(z.load_state(self.root)["status"], "asking")

    def test_ceo_direct_session_chat_wins_over_allowfrom(self):
        # U5: the CEO's Telegram direct session names the owner chat; it wins over the plain
        # allowFrom order (even when allowFrom lists another non-operator chat first).
        self.tg(allow=[OPERATOR, OWNER])
        (self.root / "state").mkdir()
        (self.root / "state" / "sessions.json").write_text(json.dumps({
            "agent:main:telegram:default:direct:%s" % OPERATOR_B: {"updatedAt": 700},
            "agent:main:telegram:direct:%s" % OWNER: {"updatedAt": 500},
            "agent:main:main": {"updatedAt": 900}}))
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OPERATOR_B, ""))
        rc, out = self.run_cmd("start", "--dry-run")
        self.assertIn("telegram %s" % OPERATOR_B, out); self.assertNotIn("unresolved", out)
        self.assertEqual(self.run_cmd("gate")[0], 0)
        self.assertEqual(self.run_cmd("start")[0], 0)
        for argv in self.agent_argv():
            self.assertEqual(argv[argv.index("--reply-to") + 1], OPERATOR_B)
        # the CEO's newest direct session wins among several; no direct session -> allowFrom order
        (self.root / "state" / "sessions.json").write_text(json.dumps({
            "agent:main:telegram:default:direct:%s" % OPERATOR_B: {"updatedAt": 300},
            "agent:main:telegram:default:direct:%s" % OWNER: {"updatedAt": 500}}))
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OWNER, ""))
        (self.root / "state" / "sessions.json").write_text("{}")
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OWNER, ""))

    def test_owner_id_in_operator_list_is_not_rejected_on_her_own_box(self):
        # U5: LeAnne Dolce's shape. Every allowFrom id is in the operator list, and the owner's own id
        # (6663821679 is a BlackCEO team member) is one of them. Her CEO's direct Telegram session
        # names it -> it is the owner chat (not the operators, not the app chat).
        third = sorted(z.OPERATOR_CHAT_IDS)[2]
        self.tg(allow=[OPERATOR, third, OPERATOR_B])
        (self.root / "state").mkdir()
        (self.root / "state" / "sessions.json").write_text(json.dumps({
            "agent:main:telegram:default:direct:%s" % OPERATOR_B: {"updatedAt": 5}}))
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OPERATOR_B, ""))
        rc, out = self.run_cmd("start", "--dry-run")
        self.assertIn("telegram %s" % OPERATOR_B, out); self.assertNotIn("unresolved", out)
        # the operator bot's own DM (named account) is not the owner's chat, even when newer
        (self.root / "state" / "sessions.json").write_text(json.dumps({
            "agent:main:telegram:operator:direct:%s" % OPERATOR: {"updatedAt": 9},
            "agent:main:telegram:direct:%s" % OPERATOR_B: {"updatedAt": 5}}))
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OPERATOR_B, ""))
        # an operator id that is NOT the CEO's direct chat is still rejected: no owner on this box
        self.tg(allow=[OPERATOR, OPERATOR_B])
        (self.root / "state" / "sessions.json").write_text(json.dumps({
            "agent:rescue:telegram:direct:%s" % OPERATOR_B: {"updatedAt": 10}}))
        self.assertEqual(z.owner_route(self.root, "main"), ("app", "", ""))
        # an operator-list id with no CEO direct session is still rejected in allowFrom order:
        # the operator filter never is relaxed for plain allowFrom ids
        self.tg(allow=[OPERATOR_B, OPERATOR, third])
        (self.root / "state" / "sessions.json").write_text("{}")
        self.assertEqual(z.owner_route(self.root, "main"), ("app", "", ""))

    def test_ceo_direct_session_in_sqlite_store_is_preferred(self):
        # U5: OpenClaw 2026.9+ keeps sessions in the agent's SQLite db (session_nodes), not sessions.json.
        import sqlite3
        self.tg(allow=[OPERATOR, OPERATOR_B])
        db = self.root / "agents" / "main" / "agent" / "openclaw-agent.sqlite"
        db.parent.mkdir(parents=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE session_nodes (session_key TEXT PRIMARY KEY, updated_at INTEGER)")
        con.execute("INSERT INTO session_nodes VALUES (?, ?)",
                    ("agent:main:telegram:default:direct:%s" % OWNER, 1797900000000))
        con.execute("INSERT INTO session_nodes VALUES (?, ?)",
                    ("agent:main:telegram:default:direct:%s" % OPERATOR, 1))
        con.commit(); con.close()
        self.assertEqual(z.owner_route(self.root, "main"), ("telegram", OWNER, ""))
        self.assertEqual(self.run_cmd("gate")[0], 0)

    def test_allowfrom_of_three_operator_ids_without_a_direct_session_is_unresolved(self):
        # U5: three allowFrom ids all in the operator list and no CEO direct session -> no owner chat:
        # gate refuses and start sends nothing (never the app chat).
        self.tg(allow=[OPERATOR, OPERATOR_B, sorted(z.OPERATOR_CHAT_IDS)[2]])
        self.assertEqual(z.owner_route(self.root, "main"), ("app", "", ""))
        self.assertEqual(self.run_cmd("gate")[0], 3)
        self.assertNotEqual(self.run_cmd("start")[0], 0)
        self.assertEqual(self.agent_argv(), [])
        self.assertFalse(z.state_path(self.root).exists())

    def test_first_question_that_fails_to_send_is_resent_without_a_second_welcome(self):
        (self.fake / "fail-question").write_text("x")
        self.assertEqual(self.run_cmd("start")[0], 1)
        st = z.load_state(self.root)
        self.assertEqual(st["status"], "asking"); self.assertFalse(st["question_sent"])
        (self.fake / "fail-question").unlink()
        self.assertEqual(self.run_cmd("start")[0], 0)
        self.assertTrue(z.load_state(self.root)["question_sent"])
        prompts = (self.fake / "prompts.log").read_text()
        self.assertEqual(prompts.count("updated to the newest version"), 1)  # welcome once
        self.run_cmd("start"); self.assertEqual(len(self.calls("agent")), 3)

    def test_failed_write_is_not_reported_as_done_and_is_retried(self):
        self.run_cmd("start")
        (self.fake / "fail-config").write_text("x")
        _, out = self.run_cmd("answer", "--text", "Queenie")
        self.assertNotIn("Got it", out); self.assertIn("could not finish", out)
        a = z.load_state(self.root)["answers"]["main"]
        self.assertTrue(a["identity_md"]); self.assertFalse(a["config"])
        (self.fake / "fail-config").unlink()
        self.run_cmd("start")  # the next update run finishes it
        a = z.load_state(self.root)["answers"]["main"]
        self.assertTrue(a["config"]); self.assertEqual(self.names()["main"], "Queenie, CEO / Master Orchestrator")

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
        self.assertIn("body", ident)  # only the heading changed
        self.assertTrue((self.tmp / "ws-main" / "IDENTITY.md").read_text().startswith("# Queenie, CEO / Master Orchestrator\n"))
        self.assertEqual(self.names()["dept-creative-media"], "Mark, Head of Creative & Media")
        sid = [c for c in self.calls("agents")]
        self.assertTrue(any(c[1] == "set-identity" and "Mark, Head of Creative & Media" in c for c in sid))
        patches = [r for r in Hand.log if r[0] == "PATCH"]
        self.assertEqual([p[1] for p in patches], ["/api/agents/cc-main", "/api/agents/dept-creative-media"])
        self.assertTrue(all(p[2] == "acme.example.com" for p in Hand.log))  # never bare localhost
        self.assertEqual(json.loads(patches[1][3]), {"name": "Mark, Head of Creative & Media"})
        self.assertTrue(z.load_state(self.root)["answers"]["dept-creative-media"]["command_center"])

    # persona detection (CEO keeps a name given any of the three ways)
    def set_ws(self, aid, text):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        ws = next(a["workspace"] for a in cfg["agents"]["list"] if a["id"] == aid)
        (Path(ws) / "IDENTITY.md").write_text(text)

    def test_ceo_persona_in_identity_md_name_line_is_kept(self):
        self.set_ws("main", "# IDENTITY.md - Who Am I?\n\n- **Name:** Lola\n")
        _, items = z.build_plan(self.root)
        self.assertNotIn("main", [i["id"] for i in items])

    def test_ceo_persona_in_config_identity_name_is_kept(self):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["list"][0]["identity"] = {"name": "Lola"}
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        _, items = z.build_plan(self.root)
        self.assertNotIn("main", [i["id"] for i in items])

    def test_ceo_persona_from_live_identity_name_is_kept(self):
        with mock.patch.object(z, "_live_identity_names", return_value={"main": "Lola"}):
            _, items = z.build_plan(self.root)
        self.assertNotIn("main", [i["id"] for i in items])

    def test_template_placeholder_name_is_still_asked(self):
        self.set_ws("main", "# IDENTITY.md\n\n- **Name:** _(pick something you like)_\n")
        _, items = z.build_plan(self.root)
        self.assertEqual(items[0]["id"], "main")

    # IDENTITY.md writing
    def test_identity_name_line_is_replaced_not_duplicated(self):
        d = self.tmp / "w"; d.mkdir()
        (d / "IDENTITY.md").write_text("# Queenie, CEO / Master Orchestrator\n\n- **Name:** Queenie\n- **Role:** x\n")
        z.write_identity(d, "Lola, CEO / Master Orchestrator")
        t = (d / "IDENTITY.md").read_text()
        self.assertEqual(t.count("Queenie"), 0)
        self.assertIn("- **Name:** Lola, CEO / Master Orchestrator", t); self.assertIn("- **Role:** x", t)

    def test_template_heading_is_kept_when_name_line_exists(self):
        d = self.tmp / "w2"; d.mkdir()
        (d / "IDENTITY.md").write_text("# IDENTITY.md - Who Am I?\n\n- **Name:**\n")
        z.write_identity(d, "Lola, CEO / Master Orchestrator")
        t = (d / "IDENTITY.md").read_text()
        self.assertTrue(t.startswith("# IDENTITY.md - Who Am I?")); self.assertIn("- **Name:** Lola, CEO", t)

    def test_marker_comment_first_line_gets_one_heading_after_it(self):
        d = self.tmp / "w3"; d.mkdir()
        (d / "IDENTITY.md").write_text("<!-- zhc:head -->\nbody\n")
        z.write_identity(d, "Mark, Head of Creative & Media")
        z.write_identity(d, "Mark, Head of Creative & Media")
        t = (d / "IDENTITY.md").read_text().split("\n")
        self.assertEqual(t[0], "<!-- zhc:head -->"); self.assertEqual(t[1], "# Mark, Head of Creative & Media")
        self.assertEqual(sum(1 for l in t if l.startswith("# ")), 1)

    # recovery
    def test_pointer_is_in_ceo_identity_while_asking_and_gone_when_done(self):
        self.run_cmd("start")
        self.assertIn("answer --text", (self.tmp / "ws-main" / "IDENTITY.md").read_text())
        self.run_cmd("answer", "--text", "Queenie")  # a name write keeps the pointer
        self.assertIn("zhc-welcome:begin", (self.tmp / "ws-main" / "IDENTITY.md").read_text())
        for _ in range(11): self.run_cmd("answer", "--text", "skip")
        self.assertNotIn("zhc-welcome", (self.tmp / "ws-main" / "IDENTITY.md").read_text())

    def test_unanswered_question_is_asked_again_with_instructions_after_a_day(self):
        self.run_cmd("start"); self.assertEqual(len(self.calls("agent")), 2)
        self.run_cmd("start"); self.assertEqual(len(self.calls("agent")), 2)  # too soon
        st = z.load_state(self.root); st["question_at"] -= z.REASK_SECONDS + 5; z.save_state(self.root, st)
        self.run_cmd("start"); self.assertEqual(len(self.calls("agent")), 3)
        self.assertIn("answer --text", (self.fake / "prompts.log").read_text().split("====")[-2])
        self.run_cmd("start"); self.assertEqual(len(self.calls("agent")), 3)  # timer reset

    # skip phrases, final text, gate phase
    def test_skip_phrases_and_names(self):
        for t in ("skip it", "No thanks", "keep it", "Skip.", "none", "leave it"):
            self.assertTrue(z.is_skip(t), t)
        for t in ("Noah", "Mark", "Nora", "Queenie"):
            self.assertFalse(z.is_skip(t), t)
        for t in ("No, call her Ava", "no, let's go with Ava"):
            self.assertFalse(z.is_skip(t), t)

    def test_name_is_pulled_out_of_a_chatty_reply(self):
        for raw, want in (("Call him Mark", "Mark"), ("I like Queenie", "Queenie"), ("Mark please", "Mark"),
                          ("No, call her Ava", "Ava"), ("How about Zoe?", ""), ("What does this mean?", ""),
                          ("José", "José"), ("Zoë", "Zoë"), ("Renée", "Renée"), ("André", "André"),
                          ("Mary Ann", "Mary Ann"), ("my dog is named Rex and he is great", "")):
            self.assertEqual(z.clean_name(raw), want, raw)

    def test_chatty_and_question_replies_write_the_bare_name_or_nothing(self):
        self.run_cmd("start")
        self.run_cmd("answer", "--text", "Call him Queenie")
        self.assertEqual(self.names()["main"], "Queenie, CEO / Master Orchestrator")
        for _ in range(4): self.run_cmd("answer", "--text", "skip")
        _, out = self.run_cmd("answer", "--text", "What does this mean?")
        self.assertIn("could not use", out)
        self.assertEqual(self.names()["dept-creative-media"], "Head Of Creative & Media")
        self.run_cmd("answer", "--text", "José")
        self.assertEqual(self.names()["dept-creative-media"], "José, Head of Creative & Media")
        self.assertIn("# José, Head of Creative & Media", (self.tmp / "ws-creative-media" / "IDENTITY.md").read_text())

    def test_state_and_identity_files_stay_readable_and_script_path_is_quoted(self):
        self.run_cmd("start"); self.run_cmd("answer", "--text", "Queenie")
        for f in (z.state_path(self.root), self.tmp / "ws-main" / "IDENTITY.md"):
            self.assertEqual(f.stat().st_mode & 0o044, 0o044, f)
        self.assertIn(z.shlex.quote(os.path.abspath(z.__file__)), z.protocol_text())

    def test_finished_chat_does_not_look_up_the_roster_again(self):
        self.run_cmd("start")
        with mock.patch.object(z, "build_plan", side_effect=AssertionError("planned")):
            self.run_cmd("start")

    def test_send_timeout_counts_as_sent_so_no_second_welcome(self):
        import subprocess
        with mock.patch.object(z.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            self.assertTrue(z.deliver(self.root, "main", "hi"))

    def test_final_message_ends_with_the_sign_off(self):
        self.assertTrue(z.final_text("OK, keeping the standard name.").endswith("say hello to any of them."))

    def test_only_convert_phase_receipt_opens_the_gate(self):
        for phase in ("retire", None):  # partial retire run and missing phase never open it
            (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
                json.dumps({"completed": True, "finished_phase": phase}))
            self.assertEqual(self.run_cmd("gate")[0], 3, phase)
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"completed": True, "finished_phase": "add"}))
        self.assertEqual(self.run_cmd("gate")[0], 3)
        (self.root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"completed": True, "finished_phase": "convert"}))
        self.assertEqual(self.run_cmd("gate")[0], 0)

    def test_cc_failure_does_not_undo_local_writes(self):
        self.srv.shutdown(); self.srv.server_close()
        self.run_cmd("start"); self.run_cmd("answer", "--text", "Queenie")
        a = z.load_state(self.root)["answers"]["main"]
        self.assertTrue(a["identity_md"]); self.assertFalse(a["command_center"])


if __name__ == "__main__":
    unittest.main()
