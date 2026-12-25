"""Tests for owner_approval.py against a fake Command Center on loopback."""
import hashlib
import json
import os
import shlex
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_approval as oa  # noqa: E402

STATE = {"posts": 0, "status": "pending", "auth": [], "bodies": [], "chat": [], "chat_reply": None, "yes": None}
LATER, PAST = "2099-01-01T00:00:00.000Z", "2026-01-01T00:00:00.000Z"


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        STATE["auth"].append(self.headers.get("Authorization"))
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.endswith("/chat-decision"):
            body = json.loads(raw or b"{}")
            STATE["chat"].append((self.path, body))
            code, out = STATE["chat_reply"] or (200, {"status": "approved", "approval_id": "apr_12345678"})
            if code == 200:
                STATE["status"] = "approved" if out.get("status") == "approved" else "changes_requested"
            return self._send(code, out)
        if self.path != "/api/approval-requests":
            return self._send(404, {})
        STATE["posts"] += 1
        STATE["bodies"].append(json.loads(raw or b"{}"))
        self._send(201, {"request_id": "req_abc123", "status": "pending", "path": "/approvals/req_abc123", "approval_url": None})

    def do_GET(self):
        STATE["auth"].append(self.headers.get("Authorization"))
        if self.path == "/api/launch-approvals/apr_12345678":
            return self._send(200, STATE["yes"])
        if self.path != "/api/approval-requests/req_abc123":
            return self._send(404, {})
        out = {"status": STATE["status"], "short_code": "req_ab", "approve_by": "2026-11-19T00:00:00Z"}
        if STATE["status"] == "approved":
            out["approval_id"] = "apr_12345678"
        self._send(200, out)


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ.update(MISSION_CONTROL_URL=f"http://127.0.0.1:{self.srv.server_port}",
                          MC_API_TOKEN="tok_test", OWNER_APPROVAL_STATE_DIR=self.tmp)
        STATE.update(posts=0, status="pending", auth=[], bodies=[], chat=[], chat_reply=None,
                     yes={"active": True, "revoked": False, "expires_at": LATER})

    def req(self, **kw):
        base = dict(kind="publish", location_id="LOC1", action="social_publish", object_key="wk-46",
                    plan_sha256="a" * 64, summary="Nine posts go out Nov 9-15.", preview_text="Post 1: hello")
        base.update(kw)
        return oa.request_approval(**base)

    def test_request_returns_absolute_link_and_bearer(self):
        rec = self.req()
        self.assertTrue(rec["approval_url"].startswith("http://127.0.0.1:"))
        self.assertTrue(rec["approval_url"].endswith("/approvals/req_abc123"))
        self.assertEqual(STATE["auth"][0], "Bearer tok_test")

    def test_same_plan_is_not_requested_twice(self):
        self.req()
        again = self.req()
        self.assertTrue(again["reused"])
        self.assertEqual(STATE["posts"], 1)

    def approved(self, **kw):
        rec = self.req(**kw)
        STATE["status"] = "approved"
        return oa.check_status(rec["request_id"])

    def answers(self, rid, **request):
        """Command Center hands out request `rid` from now on; the old one stays readable."""
        old_get, old_post = Fake.do_GET, Fake.do_POST
        self.addCleanup(lambda: (setattr(Fake, "do_GET", old_get), setattr(Fake, "do_POST", old_post)))

        def do_POST(h):
            h.rfile.read(int(h.headers.get("Content-Length", 0)))
            STATE["posts"] += 1
            h._send(201, dict({"request_id": rid, "status": "pending", "path": f"/approvals/{rid}"}, **request))

        def do_GET(h):
            if h.path == f"/api/approval-requests/{rid}":
                return h._send(200, dict({"status": "pending"}, **request))
            old_get(h)
        Fake.do_POST, Fake.do_GET = do_POST, do_GET

    def test_a_dead_yes_is_never_reused_for_any_kind(self):
        for n, (dead, kind) in enumerate([(d, k) for d in ("run out", "taken back") for k in oa.KINDS]):
            for status_first in (False, True):
                with self.subTest(dead=dead, kind=kind, status_first=status_first):
                    self.setUp()
                    first = self.approved(kind=kind)
                    STATE["yes"] = {"active": False, "revoked": dead == "taken back",
                                    "expires_at": PAST if dead == "run out" else LATER}
                    self.answers(f"req_new{n}")
                    if status_first:
                        self.assertEqual(oa.main(["status", "--request-id", first["request_id"]]), oa.EXIT_EXPIRED)
                    again = self.req(kind=kind)
                    self.assertFalse(again["reused"])
                    self.assertEqual((again["request_id"], again["status"], again["approval_id"]),
                                     (f"req_new{n}", "pending", None))
                    self.assertEqual(self.req(kind=kind)["request_id"], f"req_new{n}", "the new question is asked once")
                    self.assertEqual(STATE["posts"], 2)
                    self.doCleanups()

    def test_a_request_nobody_answered_in_time_is_asked_anew(self):
        self.req()
        STATE["status"] = "expired"
        self.answers("req_new")
        self.assertEqual(self.req()["request_id"], "req_new")

    def test_without_command_center_the_saved_end_decides(self):
        rec = self.approved()
        os.environ["MISSION_CONTROL_URL"] = "http://127.0.0.1:1"
        self.assertEqual(self.req()["approval_id"], "apr_12345678")
        for end in (PAST, None, "soon"):
            with self.subTest(end=end):
                oa._save(dict(rec, approval_expires_at=end))
                with self.assertRaises(oa.ApprovalError):
                    self.req()

    def test_a_waiting_request_is_reused_without_command_center(self):
        self.req()
        os.environ["MISSION_CONTROL_URL"] = "http://127.0.0.1:1"
        self.assertTrue(self.req()["reused"])

    def test_an_older_command_center_that_hands_the_dead_request_back_is_named(self):
        self.approved()
        STATE["yes"] = {"active": False, "revoked": True, "expires_at": LATER}
        with self.assertRaisesRegex(oa.ApprovalError, "older version"):
            self.req()

    def test_a_chat_yes_on_a_dead_yes_does_not_hand_out_the_dead_id(self):
        rec = self.approved()
        STATE["yes"] = {"active": False, "revoked": True, "expires_at": LATER}
        with self.assertRaises(oa.ApprovalError):
            oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)

    def test_body_matches_final_contract(self):
        self.req(preview_url="https://x.test/p")
        b = STATE["bodies"][0]
        self.assertEqual(b["kind"], "publish")
        self.assertEqual(b["preview"]["text"], "Post 1: hello")
        self.assertEqual(b["preview"]["links"][0]["url"], "https://x.test/p")
        for k in ("location_id", "action", "object_key", "plan_sha256", "title", "summary"):
            self.assertIn(k, b)
        self.assertNotIn("preview_text", b)

    def test_the_two_follow_up_answers_travel_and_the_owner_reads_them(self):
        """Skill 44 builds a follow-up only on a yes that carries both answers; nothing sent them."""
        ask = dict(kind="plan_build", action="follow_up.draft")
        rec = self.req(re_entry="ONCE", **ask)
        self.assertEqual(STATE["bodies"][0]["plan_answers"], {"publish": "DRAFT", "reentry": "ONCE"})
        self.assertIn("drafted only, not switched on", oa.owner_message(rec))
        self.assertIn("go through it once.", oa.owner_message(oa._load(rec["request_id"]), reminder=True))
        self.assertTrue(self.req(re_entry="ONCE", **ask)["reused"])
        self.assertFalse(self.req(re_entry="ALLOW-MULTIPLE", **ask)["reused"], "another answer is another question")
        self.assertEqual(STATE["bodies"][1]["plan_answers"]["reentry"], "ALLOW-MULTIPLE")
        self.req(**ask)
        self.assertNotIn("plan_answers", STATE["bodies"][2])
        for wrong in (dict(kind="publish", re_entry="ONCE"), dict(ask, re_entry="maybe")):
            with self.assertRaises(oa.ApprovalError):
                self.req(**wrong)
        self.assertEqual(STATE["posts"], 3)

    def test_shell_export_binds_gate_env(self):
        import io, contextlib
        rec = self.req()
        STATE["status"] = "approved"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            oa.main(["status", "--request-id", rec["request_id"], "--shell"])
        out = buf.getvalue()
        for line in ("export CAF_APPROVAL_ID=apr_12345678", "export CAF_WRITE_ACTION=social_publish",
                     "export CAF_OBJECT_KEY=wk-46", "export CAF_PLAN_SHA256=" + "a" * 64):
            self.assertIn(line, out)

    def test_changed_plan_makes_a_new_request(self):
        self.req()
        self.req(plan_sha256="b" * 64)
        self.assertEqual(STATE["posts"], 2)

    def test_pending_has_no_approval_id(self):
        rec = self.req()
        out = oa.check_status(rec["request_id"])
        self.assertEqual(out["status"], "pending")
        self.assertIsNone(out["approval_id"])

    def test_approved_returns_id_and_shell_export(self):
        rec = self.req()
        STATE["status"] = "approved"
        out = oa.check_status(rec["request_id"])
        self.assertEqual(out["approval_id"], "apr_12345678")

    def test_approved_without_id_is_refused(self):
        rec = self.req()
        STATE["status"] = "approved"
        orig = Fake.do_GET

        def bad(self):
            self._send(200, {"status": "approved"})
        Fake.do_GET = bad
        try:
            with self.assertRaises(oa.ApprovalError):
                oa.check_status(rec["request_id"])
        finally:
            Fake.do_GET = orig

    def test_unknown_status_is_not_approval(self):
        rec = self.req()
        STATE["status"] = "maybe"
        with self.assertRaises(oa.ApprovalError):
            oa.check_status(rec["request_id"])

    def test_message_always_has_link_and_preview(self):
        rec = self.req()
        for kw in ({}, {"reminder": True}, {"chat_said_approved": True}):
            msg = oa.owner_message(rec, **kw)
            self.assertIn(rec["approval_url"], msg)
            self.assertIn("Post 1: hello", msg)
            self.assertNotIn("awaiting your approval", msg.lower())

    def test_chat_approved_fallback_gives_link_and_does_not_proceed(self):
        rec = self.req()
        msg = oa.owner_message(rec, chat_said_approved=True)
        self.assertIn(rec["approval_url"], msg)
        self.assertIn("recorded your approval", msg)
        self.assertNotIn("Command Center to confirm", msg)
        self.assertNotIn("Please use the button or the link", msg)

    def test_unreachable_fails_closed(self):
        os.environ["MISSION_CONTROL_URL"] = "http://127.0.0.1:1"
        with self.assertRaises(oa.ApprovalError):
            self.req()

    def test_plain_http_non_loopback_refused(self):
        os.environ["MISSION_CONTROL_URL"] = "http://example.com"
        with self.assertRaises(oa.ApprovalError):
            self.req()

    def test_cli_exit_codes(self):
        rec = self.req()
        self.assertEqual(oa.main(["status", "--request-id", rec["request_id"]]), oa.EXIT_PENDING)
        STATE["status"] = "approved"
        self.assertEqual(oa.main(["status", "--request-id", rec["request_id"], "--shell"]), oa.EXIT_OK)

    def test_token_never_printed(self):
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            oa.main(["request", "--kind", "publish", "--action", "x", "--plan-sha256", "c" * 64,
                     "--summary", "s", "--location-id", "L"])
        self.assertNotIn("tok_test", buf.getvalue())

REF = "telegram:555:9001"


class ChatApprovals(T):
    """The owner answers in chat, by button, or in Command Center: every kind, one path."""

    def test_every_kind_message_has_inline_preview_code_link_and_three_ways(self):
        for kind in oa.KINDS:
            rec = self.req(kind=kind, object_key="k-" + kind, plan_sha256=kind.encode().hex().ljust(64, "0")[:64],
                           preview_text=f"Headline for {kind}")
            msg = oa.owner_message(rec)
            self.assertIn(f"Headline for {kind}", msg, kind)                 # inline, not behind a link
            self.assertIn("Code: " + rec["request_id"][:6], msg, kind)
            self.assertIn(rec["approval_url"], msg, kind)
            self.assertIn("Reply right here", msg, kind)
            self.assertIn("button", msg, kind)
            self.assertIn("Command Center", msg, kind)
            self.assertNotIn("awaiting your approval", msg.lower(), kind)

    def test_unknown_kind_refused_before_any_request(self):
        with self.assertRaises(oa.ApprovalError):
            self.req(kind="made_up")
        self.assertEqual(STATE["posts"], 0)

    def test_preview_files_text_inline_images_attached(self):
        d = Path(tempfile.mkdtemp())
        (d / "copy.md").write_text("HERO: Grow your business this Black Friday")
        (d / "wire.png").write_bytes(b"\x89PNG")
        (d / "mock.pdf").write_bytes(b"%PDF")
        text, atts = oa.collect_preview([str(d / "copy.md"), str(d / "wire.png"), str(d / "mock.pdf")])
        self.assertIn("HERO: Grow your business", text)
        self.assertEqual([Path(a).name for a in atts], ["wire.png", "mock.pdf"])
        rec = self.req(preview_text=text, attachments=atts, kind="design_board")
        msg = oa.owner_message(rec)
        self.assertIn("HERO: Grow your business", msg)
        self.assertIn("wire.png", msg)
        self.assertIn("mock.pdf", msg)
        with self.assertRaises(oa.ApprovalError):
            oa.collect_preview([str(d / "nope.png")])
        (d / "x.zip").write_bytes(b"PK")
        with self.assertRaises(oa.ApprovalError):
            oa.collect_preview([str(d / "x.zip")])

    def test_chat_decision_approve_sends_contract_body_and_returns_cc_id(self):
        rec = self.req()
        out = oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)
        path, body = STATE["chat"][0]
        self.assertEqual(path, "/api/approval-requests/req_abc123/chat-decision")
        self.assertEqual({k: v for k, v in body.items() if k != "received_at"},
                         {"decision": "approve", "channel": "telegram", "source_message_ref": REF,
                          "verification_class": "recorded_consent_not_cryptographically_sealed"})
        self.assertTrue(body["received_at"])
        self.assertEqual(STATE["auth"][-1], "Bearer tok_test")
        self.assertEqual(out["status"], "approved")
        self.assertEqual(out["approval_id"], "apr_12345678")           # read back from Command Center
        self.assertEqual(oa.main(["status", "--request-id", rec["request_id"]]), oa.EXIT_OK)

    def test_chat_decision_cli_approve_exit_and_shell_exports(self):
        import io, contextlib
        rec = self.req()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = oa.main(["chat-decision", "--request-id", rec["request_id"], "--decision", "approve",
                          "--channel", "telegram", "--source-message-ref", REF, "--shell"])
        self.assertEqual(rc, oa.EXIT_OK)
        self.assertIn("export CAF_APPROVAL_ID=apr_12345678", buf.getvalue())

    def test_chat_decision_changes_carries_note_and_exit_4(self):
        import io, contextlib
        rec = self.req()
        STATE["chat_reply"] = (200, {"status": "changes_requested", "approval_id": None})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = oa.main(["chat-decision", "--request-id", rec["request_id"], "--decision", "changes",
                          "--channel", "webchat", "--source-message-ref", "webchat:sess1:77",
                          "--note", "shorter headline"])
        self.assertEqual(rc, oa.EXIT_CHANGES)
        self.assertEqual(STATE["chat"][0][1]["note"], "shorter headline")
        self.assertEqual(STATE["chat"][0][1]["decision"], "changes")
        self.assertNotIn("apr_", buf.getvalue())
        self.assertIsNone(oa.check_status(rec["request_id"]).get("approval_id"))

    def test_refusal_reason_is_relayed_with_link_and_nothing_is_approved(self):
        import io, contextlib
        for code in (403, 409):
            STATE.update(chat=[], chat_reply=(code, {"reason": "That message did not come from the account owner."}))
            rec = self.req(object_key=f"obj-{code}")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = oa.main(["chat-decision", "--request-id", rec["request_id"], "--decision", "approve",
                              "--channel", "telegram", "--source-message-ref", REF])
            self.assertEqual(rc, oa.EXIT_REFUSED)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["status"], "refused")
            self.assertIn("did not come from the account owner", out["reason"])
            self.assertIn("did not come from the account owner", out["owner_message"])
            self.assertIn(rec["approval_url"], out["owner_message"])
            self.assertIn("Code: ", out["owner_message"])
            self.assertIn("reply right here", out["owner_message"])      # asks again in the same chat
            self.assertIsNone(oa._load(rec["request_id"]).get("approval_id"))

    def test_approve_answer_that_is_not_approved_is_not_trusted(self):
        rec = self.req()
        STATE["chat_reply"] = (200, {"status": "pending"})
        with self.assertRaises(oa.ApprovalError):
            oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)

    def test_approved_but_readback_not_approved_fails_closed(self):
        rec = self.req()
        orig = Fake.do_GET

        def pending(self):
            self._send(200, {"status": "pending"})
        Fake.do_GET = pending
        try:
            with self.assertRaises(oa.ApprovalError):
                oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)
        finally:
            Fake.do_GET = orig

    def test_already_approved_is_never_asked_or_posted_again(self):
        rec = self.req()
        oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)
        n = len(STATE["chat"])
        again = oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref="telegram:555:9002")
        self.assertEqual(len(STATE["chat"]), n)
        self.assertTrue(again["already_approved"])
        self.assertEqual(again["approval_id"], "apr_12345678")
        again2 = self.req()                                  # same plan, already approved: reused, no new POST
        self.assertTrue(again2["reused"])
        self.assertEqual(STATE["posts"], 1)

    def test_made_up_or_mismatched_message_reference_refused_locally(self):
        rec = self.req()
        for ref in ("", "just yes", "telegram:555", "webchat:s:1"):
            with self.assertRaises(oa.ApprovalError):
                oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=ref)
        self.assertEqual(STATE["chat"], [])

    def test_agent_text_is_never_a_decision_field(self):
        # the only things sent are decision, channel, source_message_ref, note: no approval id, no actor
        rec = self.req()
        oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)
        self.assertEqual(set(STATE["chat"][0][1]),
                         {"decision", "channel", "source_message_ref", "verification_class", "received_at"})

    def test_any_channel_is_accepted_and_audit_fields_travel(self):
        for ch in ("whatsapp", "sms", "imessage", "slack", "discord", "mac-app", "telegram", "webchat"):
            STATE.update(chat=[], chat_reply=None)
            rec = self.req(object_key=f"obj-{ch}")
            ref = f"{ch}:chat42:msg7"
            out = oa.chat_decision(rec["request_id"], decision="approve", channel=ch, source_message_ref=ref,
                                   verbatim_text="yes post it", sender_ref="owner-1", received_at="2026-12-01T15:00:00Z")
            body = STATE["chat"][0][1]
            self.assertEqual((body["channel"], body["source_message_ref"]), (ch, ref))
            self.assertEqual((body["verbatim_text"], body["sender_ref"], body["received_at"]),
                             ("yes post it", "owner-1", "2026-12-01T15:00:00Z"))
            self.assertEqual(out["status"], "approved")

    def test_channel_must_be_a_plain_slug_and_match_the_reference(self):
        rec = self.req()
        for ch, ref in (("", REF), ("Telegram Chat", REF), ("sms", REF), ("x" * 40, "x" * 40 + ":a:b")):
            with self.assertRaises(oa.ApprovalError):
                oa.chat_decision(rec["request_id"], decision="approve", channel=ch, source_message_ref=ref)
        self.assertEqual(STATE["chat"], [])

    def test_cli_accepts_any_channel_slug_and_email_deploy_qc_session_kinds(self):
        self.assertIn("email_deploy", oa.KINDS)
        self.assertIn("qc_session", oa.KINDS)
        rec = self.req(kind="email_deploy", object_key="seq-1")
        rc = oa.main(["chat-decision", "--request-id", rec["request_id"], "--decision", "approve",
                      "--channel", "whatsapp", "--source-message-ref", "whatsapp:+15551230000:abc",
                      "--verbatim-text", "do it"])
        self.assertEqual(rc, oa.EXIT_OK)
        self.assertEqual(STATE["chat"][-1][1]["verbatim_text"], "do it")

    def _ask_copy(self, words: bytes, sha=None, files=1):
        f = Path(tempfile.mkdtemp()) / "copy.md"
        f.write_bytes(words)
        return oa.main(["request", "--kind", "copy", "--action", "page.copy", "--object-key", "job-1",
                        "--location-id", "L", "--summary", "s", *(["--preview-file", str(f)] * files),
                        "--plan-sha256", sha or hashlib.sha256(words).hexdigest()])

    def test_copy_sends_every_word_unchanged(self):
        words = ("status: APPROVED\r\n\n" + "Word \u2014 " * 2000 + "\n").encode()
        self.assertEqual(self._ask_copy(words), oa.EXIT_OK)
        self.assertEqual(STATE["bodies"][-1]["preview"]["text"].encode(), words)
        rec = json.loads(next(Path(self.tmp).glob("*.json")).read_text())
        self.assertIn("These are not all the words", rec["preview_text"])

    def test_copy_refuses_another_hash_no_file_or_two(self):
        for kw in ({"sha": "b" * 64}, {"files": 0}, {"files": 2}):
            self.assertNotEqual(self._ask_copy(b"status: APPROVED\n", **kw), oa.EXIT_OK)
        self.assertEqual(STATE["posts"], 0)

    def test_status_keeps_short_code_and_deadline(self):
        rec = self.req()
        out = oa.check_status(rec["request_id"])
        self.assertEqual(out["short_code"], "req_ab")
        self.assertEqual(out["approve_by"], "2026-11-19T00:00:00Z")

    def _fake_gateway(self):
        d = Path(tempfile.mkdtemp())
        log = d / "calls.jsonl"
        exe = d / "fakeclaw"
        exe.write_text("#!/usr/bin/env python3\nimport sys, json\n"
                       f"open({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                       "sys.exit(1 if '--presentation' in sys.argv and %s else 0)\n" % "FAIL_BUTTONS")
        return d, exe, log

    def test_deliver_telegram_sends_text_media_and_buttons_through_gateway(self):
        d, exe, log = self._fake_gateway()
        exe.write_text(exe.read_text().replace("FAIL_BUTTONS", "False"))
        exe.chmod(0o755)
        os.environ["OWNER_APPROVAL_SEND_CMD"] = shlex.quote(str(exe))
        try:
            (d / "wire.png").write_bytes(b"\x89PNG")
            rec = self.req(kind="design_board", preview_text="HERO copy", attachments=[str(d / "wire.png")])
            res = oa.deliver(rec, channel="telegram", target="555")
        finally:
            os.environ.pop("OWNER_APPROVAL_SEND_CMD")
        self.assertTrue(res["delivered"])
        argv = json.loads(log.read_text().splitlines()[0])
        self.assertEqual(argv[:6], ["message", "send", "--channel", "telegram", "--target", "555"])
        msg = argv[argv.index("--message") + 1]
        self.assertIn("HERO copy", msg)
        self.assertIn("Code: " + rec["request_id"][:6], msg)
        self.assertIn(rec["approval_url"], msg)
        self.assertEqual(argv[argv.index("--media") + 1], str(d / "wire.png"))
        self.assertIn("--presentation", argv)

    def test_deliver_retries_without_buttons_when_gateway_rejects_them(self):
        d, exe, log = self._fake_gateway()
        exe.write_text(exe.read_text().replace("FAIL_BUTTONS", "True"))
        exe.chmod(0o755)
        os.environ["OWNER_APPROVAL_SEND_CMD"] = shlex.quote(str(exe))
        try:
            rec = self.req()
            res = oa.deliver(rec, channel="telegram", target="555")
        finally:
            os.environ.pop("OWNER_APPROVAL_SEND_CMD")
        calls = [json.loads(x) for x in log.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertIn("--presentation", calls[0])
        self.assertNotIn("--presentation", calls[1])
        self.assertTrue(res["delivered"])
        self.assertFalse(res["buttons"])

    def test_deliver_gateway_failure_is_reported_not_swallowed(self):
        d = Path(tempfile.mkdtemp())
        exe = d / "bad"
        exe.write_text("#!/bin/sh\nexit 1\n")
        exe.chmod(0o755)
        os.environ["OWNER_APPROVAL_SEND_CMD"] = shlex.quote(str(exe))
        try:
            with self.assertRaises(oa.ApprovalError):
                oa.deliver(self.req(), channel="telegram", target="555")
        finally:
            os.environ.pop("OWNER_APPROVAL_SEND_CMD")

    def test_deliver_webchat_returns_text_and_files_for_the_agents_own_reply(self):
        rec = self.req(attachments=["/tmp/x.png"])
        res = oa.deliver(rec, channel="webchat")
        self.assertFalse(res["delivered"])
        self.assertIn("Code: ", res["text"])
        self.assertEqual(res["attachments"], ["/tmp/x.png"])

    def test_deliver_cli_refuses_when_already_approved(self):
        rec = self.req()
        oa.chat_decision(rec["request_id"], decision="approve", channel="telegram", source_message_ref=REF)
        self.assertEqual(oa.main(["deliver", "--request-id", rec["request_id"], "--channel", "webchat"]), oa.EXIT_USAGE)

    def test_view_urls_labeled_in_every_message_kind_and_sent_to_command_center(self):
        sheet = "https://docs.google.com/spreadsheets/d/SHEET123/edit"
        rec = self.req(kind="automation_write", preview_text="Mon: Post one\nTue: Post two",
                       view_urls=[f"Your content calendar={sheet}", "https://docs.google.com/document/d/DOC1"])
        self.assertEqual(STATE["bodies"][-1]["preview"]["links"][0],
                         {"label": "Your content calendar", "url": sheet})
        for kw in ({}, {"reminder": True}, {"chat_said_approved": True}, {"refusal": "Not the owner."}):
            msg = oa.owner_message(rec, **kw)
            self.assertIn(f"View it here (Your content calendar): {sheet}", msg, kw)
            self.assertIn("View it here: https://docs.google.com/document/d/DOC1", msg, kw)
            self.assertIn("Mon: Post one", msg, kw)                      # the posts inline too
            self.assertIn(rec["approval_url"], msg, kw)                  # and the approve link
            self.assertIn("Code: ", msg, kw)

    def test_unreadable_source_still_sends_sheet_link_posts_and_says_so(self):
        sheet = "https://docs.google.com/spreadsheets/d/SHEET123/edit"
        rec = self.req(preview_text="Post A", view_urls=[f"Weekly sheet={sheet}"])
        problem = "I could not open your Google Sheet because my Google sign-in expired; I have flagged it to be reconnected."
        msg = oa.owner_message(rec, source_problem=problem)
        for needle in (problem, sheet, "Post A", rec["approval_url"]):
            self.assertIn(needle, msg)

    def test_bad_view_link_refused_and_legacy_preview_url_still_a_link(self):
        with self.assertRaises(oa.ApprovalError):
            self.req(view_urls=["Sheet=javascript:alert(1)"])
        rec = self.req(object_key="legacy", preview_url="https://x.test/p")
        self.assertIn("https://x.test/p", oa.owner_message(rec))

    def test_view_url_cli_and_reminder_keep_the_link(self):
        import io, contextlib
        sheet = "https://docs.google.com/spreadsheets/d/S/edit?gid=0"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = oa.main(["request", "--kind", "automation_write", "--action", "social_publish", "--plan-sha256", "e" * 64,
                          "--summary", "week", "--preview-text", "Post 1", "--view-url", f"Planner sheet={sheet}",
                          "--source-problem", "Google needs a re-login.", "--message"])
        self.assertEqual(rc, oa.EXIT_OK)
        self.assertIn(f"View it here (Planner sheet): {sheet}", buf.getvalue())
        self.assertIn("Google needs a re-login.", buf.getvalue())
        rid = oa.list_pending()[0]["request_id"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            oa.main(["message", "--request-id", rid, "--reminder"])
        self.assertIn(sheet, buf.getvalue())
        self.assertIn("still waiting", buf.getvalue())

    def test_pending_lists_only_waiting_requests(self):
        a = self.req(object_key="one")
        rows = oa.list_pending()
        self.assertEqual([r["request_id"] for r in rows], [a["request_id"]])
        oa.chat_decision(a["request_id"], decision="approve", channel="telegram", source_message_ref=REF)
        self.assertEqual(oa.list_pending(), [])


if __name__ == "__main__":
    unittest.main()
