"""New-client welcome: fires once after the interview is complete and the build is verified.

Reuses the fake openclaw and fake Command Center from test_zhc_welcome.py. Fake chat ids only;
no real message is sent.
"""
import json, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zhc_welcome as z  # noqa: E402
import test_zhc_welcome as base  # noqa: E402

BUILT = {"rosterModel": "core-v1", "interviewComplete": True, "buildId": "b1",
         "buildCompletedAt": "2026-12-16T00:00:00+00:00", "closeoutStatus": "done",
         "completionVerification": {"status": "verified", "buildId": "b1"}}


class Built(unittest.TestCase):
    setUp, tearDown, run_cmd, calls = base.T.setUp, base.T.tearDown, base.T.run_cmd, base.T.calls

    def finish(self, **over):  # a fresh build: no convert phase, no convert receipt
        self.state(**over)

    def state(self, drop=(), **over):
        st = {**BUILT, **over}
        for k in drop:
            st.pop(k, None)
        (self.root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(st))

    def prompts(self):
        p = self.fake / "prompts.log"
        return p.read_text() if p.exists() else ""

    def test_fires_once_with_new_client_sentence_and_same_links(self):
        self.assertEqual(self.run_cmd("gate")[0], 0)
        self.assertEqual(self.run_cmd("start")[0], 0)
        out = self.prompts()
        self.assertIn("Your AI team is ready. You have a CEO on top and 11 department leaders.", out)
        self.assertNotIn("You have been updated", out)
        self.assertIn(z.ASSETS["video_url"], out); self.assertIn(z.ASSETS["doc_url"], out)
        n = len(self.calls("agent"))
        self.run_cmd("start"); self.run_cmd("start")
        self.assertEqual(self.prompts().count("Your AI team is ready."), 1)
        self.assertEqual(len(self.calls("agent")), n)  # no resend, no second question

    def test_never_on_partial_build_or_before_interview(self):
        for bad in ({"interviewComplete": False}, {"drop": ("interviewComplete",)},
                    {"drop": ("buildCompletedAt",)}, {"closeoutStatus": "partial"},
                    {"completionVerification": {"status": "pending", "buildId": "b1"}},
                    {"completionVerification": {"status": "verified", "buildId": "old"}},
                    {"drop": ("completionVerification",)}, {"rosterModel": "old"}):
            self.state(**bad)
            self.assertEqual(self.run_cmd("gate")[0], 3, bad)
            self.run_cmd("start")
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse((self.root / "workspace" / z.STATE_NAME).exists())

    def test_never_with_a_missing_head(self):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["list"] = [a for a in cfg["agents"]["list"] if a["id"] != "dept-finance-legal"]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        self.assertEqual(self.run_cmd("gate")[0], 3)
        self.run_cmd("start"); self.assertEqual(self.calls("agent"), [])

    def test_update_path_in_flight_is_not_a_new_client(self):
        self.state(coreCompanyPhase="added")
        self.assertEqual(self.run_cmd("gate")[0], 3)

    def test_built_gate_refuses_when_already_sent(self):
        # C2: a built box whose shared welcome marker shows message 1 went out is already-sent too.
        (self.root / "workspace" / z.STATE_NAME).write_text(json.dumps({"status": "asking", "sent_at": 1797900000}))
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3); self.assertIn("already-sent: asking", out)
        self.assertEqual(z.gate_built(self.root), (False, "already-sent: asking"))
        (self.root / "workspace" / z.STATE_NAME).write_text(json.dumps({"status": "pending-send", "failed_at": 1}))
        self.assertEqual(self.run_cmd("gate")[0], 0)

    def test_built_gate_is_a_build_verdict_owner_chat_refusal_lives_in_any_gate(self):
        base.T.tg(self, allow=[sorted(z.OPERATOR_CHAT_IDS)[0]])  # no resolvable owner chat
        self.assertEqual(z.gate_built(self.root), (True, "interview complete and workforce build verified"))
        self.assertEqual(z.any_gate(self.root), (False, z.OWNER_CHAT_UNRESOLVED, False))
        self.assertEqual(self.run_cmd("start")[0], 1)
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse((self.root / "workspace" / z.STATE_NAME).exists())

    def test_operator_hold_stops_the_built_gate(self):
        # C3: zhcWelcomeHold in build state holds the new-client gate too.
        self.state(zhcWelcomeHold="interview not started")
        rc, out = self.run_cmd("gate")
        self.assertEqual(rc, 3)
        self.assertIn("held: interview not started", out)
        self.run_cmd("start")
        self.assertEqual(self.calls("agent"), [])
        self.assertFalse((self.root / "workspace" / z.STATE_NAME).exists())

    def test_failed_send_retries_then_delivered_never_repeats(self):
        (self.fake / "fail-send").write_text("")
        self.assertEqual(self.run_cmd("start")[0], 1)
        self.assertEqual(json.loads((self.root / "workspace" / z.STATE_NAME).read_text())["status"], "pending-send")
        (self.fake / "fail-send").unlink()
        self.assertEqual(self.run_cmd("start")[0], 0)
        self.assertEqual(json.loads((self.root / "workspace" / z.STATE_NAME).read_text())["status"], "asking")
        before = self.prompts().count("Your AI team is ready.")  # the failed try plus the delivered one
        self.run_cmd("start"); self.run_cmd("start")
        self.assertEqual(before, 2)
        self.assertEqual(self.prompts().count("Your AI team is ready."), before)

    def test_update_welcome_then_build_gate_never_second(self):
        # update path fires first (convert finished), then a built-looking state must not resend
        base.T.finish(self, rosterModel="core-v1", coreCompanyPhase="retired", interviewComplete=True)
        self.run_cmd("start")
        self.assertEqual(self.prompts().count("You have been updated"), 1)
        self.state()
        self.run_cmd("start")
        self.assertNotIn("Your AI team is ready.", self.prompts())

    def test_built_welcome_then_update_gate_never_second(self):
        self.run_cmd("start")
        base.T.finish(self, rosterModel="core-v1", coreCompanyPhase="retired", interviewComplete=True)
        self.run_cmd("start")
        self.assertNotIn("You have been updated", self.prompts())
        self.assertEqual(self.prompts().count("Your AI team is ready."), 1)

    def test_dry_run_sends_nothing_and_shows_new_sentence(self):
        rc, out = self.run_cmd("start", "--dry-run")
        self.assertIn("Your AI team is ready.", out)
        self.assertEqual(self.calls("agent"), [])


if __name__ == "__main__":
    unittest.main()
