"""E8: one reply door for the agent.

`waiting` prints the E7 attention list (code, title, text, link). `reply` finds the
item by its code (or the single open item) and posts to the right Command Center
door: a question answer or an approval decision. The approval body is checked
against F3's contract.json so it cannot drift again.

Run: HOME=$(mktemp -d) python3 -m unittest test_cc_reply_door -v
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "cc_owner_questions"))
import cc_owner_questions as ccq  # noqa: E402

CONTRACT_PATH = HERE / "contract.json"

SINCE = "2026-12-06T10:00:00Z"
QUESTION_ITEM = {
    "key": "question:uuid-0001-aaaa", "source": "question", "code": "Q-ABC123",
    "title": "Landing page",
    "text": ("One card is waiting for your answer.\n"
             "Best next step: open the card and answer.\nCode: Q-ABC123"),
    "plain_ok": True, "plain_problems": [], "actions": [], "link": "/tasks/all", "since": SINCE,
}
APPROVAL_ITEM = {
    "key": "approval:req_abc123", "source": "approval", "code": "req_ab",
    "title": "Nine posts",
    "text": ("A plan is waiting for your yes.\n"
             "Best next step: say go ahead.\nCode: req_ab"),
    "plain_ok": True, "plain_problems": [], "actions": [], "link": "/approvals/req_abc123",
    "since": SINCE,
}
QUESTIONS = [{"id": "uuid-0001-aaaa", "task_id": "t1", "task_title": "Landing page",
              "short_code": "Q-ABC123", "question": "Is this for new clients?",
              "recommendation": "Yes, target new clients.", "asked_at": SINCE}]

STATE = {"attention": None, "questions": QUESTIONS, "posts": [], "attention_missing": False,
         "resume_conflict": False}

# ROW-G3: a card paused waiting on the owner, with no question to answer. The
# code is the fan-out's own `T-<id>` code (attention.ts source 6, trust-engine.ts).
BLOCKED_ITEM = {
    "key": "blocked:task-b-1", "source": "blocked", "code": "T-ABC123",
    "title": "Owner blocked card",
    "text": ("One card is paused waiting on you.\n"
             "Best next step: open the card and resume it.\nCode: T-ABC123"),
    "plain_ok": True, "plain_problems": [],
    "actions": [{"label": "Open the card", "href": "/tasks/all?task=task-b-1"}],
    "link": "/tasks/all?task=task-b-1", "since": SINCE,
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body=None, raw=None):
        data = raw if raw is not None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/attention"):
            if STATE["attention_missing"]:
                return self._send(404, raw=b"<html>not found</html>")
            return self._send(200, STATE["attention"])
        if self.path.startswith("/api/owner-questions"):
            return self._send(200, {"questions": STATE["questions"]})
        self._send(404, raw=b"<html>not found</html>")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        STATE["posts"].append((self.path, body, self.headers.get("Authorization")))
        if self.path.endswith("/chat-answer"):
            return self._send(200, {"success": True, "applied": True})
        if self.path.endswith("/chat-decision"):
            if body.get("decision") == "approve":
                return self._send(200, {"status": "approved", "approval_id": "apr_test12345"})
            return self._send(200, {"status": "changes_requested"})
        if self.path.endswith("/resume"):
            if STATE.get("resume_cas_conflict"):
                # The route's other 409: CAS_CONFLICT while the card is STILL
                # blocked. This answer did not land; it is not success.
                return self._send(409, {"error": "concurrent write", "code": "CAS_CONFLICT"})
            if STATE["resume_conflict"]:
                # The route's own answer when the card already left blocked.
                return self._send(409, {"error": "Only blocked tasks can be resumed"})
            return self._send(200, {"success": True, "task": {"id": "task-b-1", "status": "backlog"}})
        self._send(404, raw=b"<html>not found</html>")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.environ.update(HOME=self.home, MC_API_TOKEN="tok_test",
                          CC_OWNER_QUESTIONS_URL="http://127.0.0.1:%d" % self.srv.server_port)
        STATE.update(attention={"count": 2, "items": [QUESTION_ITEM, APPROVAL_ITEM]},
                     questions=QUESTIONS, posts=[], attention_missing=False,
                     resume_conflict=False, resume_cas_conflict=False)

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ccq.main(argv)
        return code, out.getvalue(), err.getvalue()

    def reply(self, text, **kw):
        argv = ["reply", "--text", text, "--chat-id", kw.pop("chat_id", "CHAT1"),
                "--source-message-ref", kw.pop("smr", "MSG1"),
                "--channel", kw.pop("channel", "telegram")]
        argv += [x for pair in kw.items() for x in pair]
        return self.run_main(argv)


class Waiting(Base):
    def test_waiting_prints_the_e7_row_fields(self):
        code, out, _ = self.run_main(["waiting"])
        self.assertEqual(code, 0)
        for piece in ("Q-ABC123", "Landing page", "Best next step", "/tasks/all",
                      "req_ab", "Nine posts", "/approvals/req_abc123"):
            self.assertIn(piece, out)

    def test_waiting_json_is_the_route_shape(self):
        code, out, _ = self.run_main(["waiting", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"count": 2, "items": [QUESTION_ITEM, APPROVAL_ITEM]})

    def test_waiting_falls_back_to_questions_when_attention_is_missing(self):
        STATE["attention_missing"] = True
        code, out, _ = self.run_main(["waiting"])
        self.assertEqual(code, 0)
        self.assertIn("Q-ABC123", out)
        self.assertIn("Recommendation: Yes, target new clients.", out)

    def test_waiting_empty_says_nothing_is_waiting(self):
        STATE["attention"] = {"count": 0, "items": []}
        code, out, _ = self.run_main(["waiting"])
        self.assertEqual(code, 0)
        self.assertIn("Nothing is waiting", out)


class Reply(Base):
    def test_question_code_hits_the_question_door(self):
        code, out, _ = self.reply("Yes, new clients. Q-ABC123")
        self.assertEqual(code, 0)
        self.assertEqual(len(STATE["posts"]), 1)
        path, body, auth = STATE["posts"][0]
        self.assertTrue(path.startswith("/api/owner-questions/Q-ABC123/chat-answer"))
        self.assertEqual(body["answer"], "Yes, new clients. Q-ABC123")
        self.assertEqual(body["channel"], "telegram")
        self.assertEqual(body["source_message_ref"], "telegram:CHAT1:MSG1")
        self.assertTrue(auth.startswith("Bearer "))
        self.assertIn("Q-ABC123", out)

    def test_approval_code_yes_hits_the_decision_door(self):
        code, out, _ = self.reply("yes req_ab go ahead")
        self.assertEqual(code, 0)
        path, body, _ = STATE["posts"][0]
        self.assertEqual(path, "/api/approval-requests/req_abc123/chat-decision")
        self.assertEqual(body["decision"], "approve")
        self.assertEqual(body["channel"], "telegram")
        self.assertEqual(body["source_message_ref"], "telegram:CHAT1:MSG1")
        self.assertEqual(body["verification_class"], "recorded_consent_not_cryptographically_sealed")
        self.assertTrue(body["received_at"])
        self.assertEqual(body["verbatim_text"], "yes req_ab go ahead")
        self.assertIn("req_ab", out)

    def test_approval_change_words_become_changes_with_the_note(self):
        code, _, _ = self.reply("no, changes req_ab: make it shorter")
        self.assertEqual(code, 0)
        _, body, _ = STATE["posts"][0]
        self.assertEqual(body["decision"], "changes")
        self.assertIn("make it shorter", body["note"])

    def test_an_unclear_reply_is_never_an_approval(self):
        code, _, _ = self.reply("hmm maybe later req_ab")
        self.assertEqual(code, 0)
        _, body, _ = STATE["posts"][0]
        self.assertEqual(body["decision"], "changes")

    def test_single_open_item_needs_no_code(self):
        STATE["attention"] = {"count": 1, "items": [APPROVAL_ITEM]}
        code, _, _ = self.reply("yes")
        self.assertEqual(code, 0)
        path, body, _ = STATE["posts"][0]
        self.assertEqual(path, "/api/approval-requests/req_abc123/chat-decision")
        self.assertEqual(body["decision"], "approve")

    def test_two_open_items_and_no_code_is_ambiguous(self):
        code, _, err = self.reply("yes")
        self.assertEqual(code, 1)
        self.assertEqual(STATE["posts"], [])
        self.assertIn("More than one item", err)

    def test_any_channel_name_is_passed_through(self):
        code, _, _ = self.reply("yes req_ab", channel="sms", chat_id="CHAT9", smr="MSG9")
        self.assertEqual(code, 0)
        _, body, _ = STATE["posts"][0]
        self.assertEqual(body["channel"], "sms")
        self.assertEqual(body["source_message_ref"], "sms:CHAT9:MSG9")

    def test_full_source_ref_with_another_channel_is_a_usage_error(self):
        code, _, err = self.run_main(["reply", "--text", "yes req_ab", "--source-message-ref",
                                      "whatsapp:CHAT1:MSG1", "--channel", "telegram"])
        self.assertEqual(code, 2)
        self.assertEqual(STATE["posts"], [])
        self.assertIn("channel", err)

    def test_an_item_with_no_reply_door_says_where_to_look(self):
        campaign = dict(APPROVAL_ITEM, key="campaign:c1", source="campaign", code="C-1A2B3C",
                        link="/campaigns/c1")
        STATE["attention"] = {"count": 1, "items": [campaign]}
        code, _, err = self.reply("yes C-1A2B3C")
        self.assertEqual(code, 9)
        self.assertEqual(STATE["posts"], [])
        self.assertIn("/campaigns/c1", err)


class BlockedCard(Base):
    """ROW-G3 — a reply of "YES T-XXXX" answers a card paused waiting on the owner.

    On main the wait list never carries the card, so `reply` answers "Nothing is
    waiting on the client, so there is no reply door for this message." On the
    branch the card is on the list under the fan-out's own T- code and the reply
    reaches the card's own resume door (the Command Center's one blocked-owner
    answer path) with the owner's exact words.
    """

    def test_yes_t_code_finds_the_card_and_reaches_its_resume_door(self):
        STATE["attention"] = {"count": 1, "items": [BLOCKED_ITEM]}
        code, out, _ = self.reply("YES T-ABC123")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(STATE["posts"]), 1)
        path, body, auth = STATE["posts"][0]
        self.assertEqual(path, "/api/tasks/task-b-1/resume")
        self.assertEqual(body["answer"], "YES T-ABC123")
        self.assertEqual(body["source"], "owner_chat")
        self.assertTrue(auth.startswith("Bearer "))
        self.assertIn("T-ABC123", out)
        self.assertIn("back in the queue", out)

    def test_on_main_the_same_reply_has_no_door(self):
        # Main's attention route has five sources; a blocked card is on none of
        # them, so the list is empty and the reply is refused before any POST.
        STATE["attention"] = {"count": 0, "items": []}
        code, _, err = self.reply("YES T-ABC123")
        self.assertEqual(code, 1)
        self.assertEqual(STATE["posts"], [])
        self.assertIn("Nothing is waiting", err)

    def test_the_card_id_comes_from_the_link_when_the_key_is_absent(self):
        item = dict(BLOCKED_ITEM, key="")
        STATE["attention"] = {"count": 1, "items": [item]}
        code, _, _ = self.reply("YES T-ABC123")
        self.assertEqual(code, 0)
        self.assertEqual(STATE["posts"][0][0], "/api/tasks/task-b-1/resume")

    def test_an_item_with_no_usable_card_id_is_refused_not_guessed(self):
        item = dict(BLOCKED_ITEM, key="blocked:", link="/tasks/all")
        STATE["attention"] = {"count": 1, "items": [item]}
        code, _, err = self.reply("YES T-ABC123")
        self.assertEqual(code, 9)
        self.assertEqual(STATE["posts"], [])
        self.assertIn("/tasks/all", err)

    def test_a_blocked_card_never_decides_an_approval(self):
        # A paused card and a pending approval on one list: the approval is chosen
        # by its own code and travels the approval door; the card's code travels
        # the resume door. Neither path can stand in for the other.
        STATE["attention"] = {"count": 2, "items": [BLOCKED_ITEM, APPROVAL_ITEM]}
        code, _, _ = self.reply("YES T-ABC123")
        self.assertEqual(code, 0)
        self.assertEqual([p[0] for p in STATE["posts"]], ["/api/tasks/task-b-1/resume"])
        self.assertNotIn("decision", STATE["posts"][0][1])

    def test_a_card_already_moving_is_success_not_an_error(self):
        STATE["attention"] = {"count": 1, "items": [BLOCKED_ITEM]}
        STATE["resume_conflict"] = True
        code, out, _ = self.reply("YES T-ABC123")
        self.assertEqual(code, 0)
        self.assertIn("already moving", out)

    def test_a_cas_conflict_while_still_blocked_is_not_success(self):
        # The route's second 409: code CAS_CONFLICT, card still blocked, this
        # answer did not land. Reporting it as success would lose the answer.
        STATE["attention"] = {"count": 1, "items": [BLOCKED_ITEM]}
        STATE["resume_cas_conflict"] = True
        code, _, err = self.reply("YES T-ABC123")
        self.assertEqual(code, 6)
        self.assertIn("still paused", err)
        self.assertIn("did not land", err)

    def test_an_explicit_no_leaves_the_card_paused(self):
        STATE["attention"] = {"count": 1, "items": [BLOCKED_ITEM]}
        code, _, err = self.reply("NO T-ABC123")
        self.assertEqual(code, 9)
        self.assertEqual(STATE["posts"], [])
        self.assertIn("paused", err)

    def test_a_not_yet_reply_leaves_the_card_paused(self):
        STATE["attention"] = {"count": 1, "items": [BLOCKED_ITEM]}
        code, _, _ = self.reply("not yet T-ABC123")
        self.assertEqual(code, 9)
        self.assertEqual(STATE["posts"], [])


class Contract(Base):
    """F3's contract.json is the authority. It is read from the working tree; until F3
    merges, it is read from F3's checked commit, so the body is checked either way."""

    F3_COMMIT = "646f34a73db5481b4ac04d478b2294591820ee80"

    def contract(self):
        if CONTRACT_PATH.exists():
            return json.loads(CONTRACT_PATH.read_text())
        p = subprocess.run(["git", "-C", str(ROOT), "show",
                            "%s:shared-utils/owner_approval/contract.json" % self.F3_COMMIT],
                           capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            self.skipTest("F3 contract.json is neither in the tree nor readable from F3's commit")
        return json.loads(p.stdout)

    def test_decision_body_matches_f3_contract(self):
        contract = self.contract()
        code, _, _ = self.reply("yes req_ab")
        self.assertEqual(code, 0)
        _, body, _ = STATE["posts"][0]
        req = set(contract["chat_decision"]["required_fields"])
        opt = set(contract["chat_decision"]["optional_fields"])
        self.assertTrue(req <= set(body), "missing required fields: %s" % sorted(req - set(body)))
        self.assertTrue(set(body) <= req | opt, "extra fields: %s" % sorted(set(body) - req - opt))
        self.assertIn(body["decision"], contract["decisions"])


class Doctrine(unittest.TestCase):
    def emit(self):
        sh = ROOT / "shared-utils" / "agents-doctrine-blocks.sh"
        p = subprocess.run(["bash", "-c", '. "$1"; emit_cc_owner_questions_block', "bash", str(sh)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_agents_md_block_is_exactly_what_the_stamper_emits(self):
        text = (ROOT / "AGENTS.md").read_text()
        m = re.search(r"<!-- CC_OWNER_QUESTIONS_V1 -->.*?<!-- END CC_OWNER_QUESTIONS_V1 -->\n",
                      text, re.S)
        self.assertIsNotNone(m, "the CC owner-questions block is missing from AGENTS.md")
        self.assertEqual(m.group(0).strip(), self.emit().strip())

    def test_version_2_says_each_stop_once_with_a_way_forward(self):
        block = self.emit()
        self.assertIn("waiting", block)
        self.assertIn("Tell support", block)
        self.assertNotIn("Never show the client an internal fault", block)

    def test_stamp_upgrades_an_existing_v1_block_in_place(self):
        sh = ROOT / "shared-utils" / "agents-doctrine-blocks.sh"
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "AGENTS.md"
            f.write_text("# Owner\nkeep me\n\n<!-- CC_OWNER_QUESTIONS_V1 -->\n"
                         "- Never show the client an internal fault.\n"
                         "<!-- END CC_OWNER_QUESTIONS_V1 -->\n\ntail stays\n")
            script = '. "$1"; stamp_cc_owner_questions "$2"; stamp_cc_owner_questions "$2"'
            p = subprocess.run(["bash", "-c", script, "bash", str(sh), str(f)],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            got = f.read_text()
            self.assertTrue(got.startswith("# Owner\nkeep me\n"))
            self.assertTrue(got.endswith("tail stays\n"))
            self.assertEqual(got.count("<!-- CC_OWNER_QUESTIONS_V1 -->"), 1)
            self.assertNotIn("Never show the client an internal fault", got)
            self.assertIn("Tell support", got)


if __name__ == "__main__":
    unittest.main()
