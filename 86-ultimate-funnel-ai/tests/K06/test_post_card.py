"""K06: the board poster child - parent lookup, ingest payload, repeat behaviour and failure states."""
import hashlib
import hmac
import http.server
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.workorders import post_card  # noqa: E402

BASE = "https://cc.example.test"
TOKEN = "cc-token-not-real-8f2a"
SECRET = "whsec-not-real-31c7"
ENV = {"MISSION_CONTROL_URL": BASE, "MC_API_TOKEN": TOKEN, "WEBHOOK_SECRET": SECRET}
GET_URL = f"{BASE}/api/tasks?campaign_id=ufa-run-a"
POST_URL = f"{BASE}/api/tasks/ingest"


def message(**changes):
    base = {
        "client_id": "client-a",
        "run_id": "run-a",
        "campaign_id": "ufa-run-a",
        "stage": "pages",
        "stage_title": "Pages",
        "department": "web-development",
        "job_id": "job:0123456789abcdef01234567",
        "title": "Work order for the pages stage, campaign run-a",
        "description": "Work order for the next stage of this campaign.",
        "idempotency_key": "run-a:pages",
        "source": "funnel-work-order",
    }
    base.update(changes)
    return base


class Board:
    """A stand-in Command Center with GET /api/tasks and POST /api/tasks/ingest."""

    def __init__(self, tasks=None):
        self.tasks = list(tasks or [])
        self.cards = {}
        self.requests = []
        self.get_error = None
        self.post_error = None
        self.get_answer = None
        self.post_answer = None

    def request(self, method, url, headers, body, timeout):
        parsed = json.loads(body) if body else None
        self.requests.append({"method": method, "url": url, "headers": dict(headers), "body": parsed,
                              "raw": body, "timeout": timeout})
        if method == "GET":
            if self.get_error is not None:
                raise self.get_error
            if self.get_answer is not None:
                return self.get_answer
            return 200, [dict(task) for task in self.tasks]
        if self.post_error is not None:
            raise self.post_error
        if self.post_answer is not None:
            return self.post_answer
        key = parsed["idempotency_key"]
        if key in self.cards:
            return 200, {"ok": True, "deduped": True, "task_id": self.cards[key]}
        card_id = f"card-{len(self.cards) + 1:04d}"
        self.cards[key] = card_id
        return 201, {"ok": True, "deduped": False, "task_id": card_id}

    @property
    def posts(self):
        return [entry for entry in self.requests if entry["method"] == "POST"]


def stage_tasks():
    return [
        {"id": "main-1", "title": "Campaign: Evening class", "source": "funnel-campaign", "campaign_id": "ufa-run-a"},
        {"id": "stage-card-pages", "title": "Pages", "source": "funnel-campaign", "campaign_id": "ufa-run-a"},
        {"id": "hidden-1", "title": "Pages", "source": "funnel-campaign", "parent_task_id": "main-1"},
        {"id": "other-1", "title": "Pages", "source": "web-development"},
    ]


class TestPostCard(unittest.TestCase):
    def test_switched_off_or_not_set_up_sends_nothing(self):
        board = Board(stage_tasks())
        for env in ({**ENV, "FUNNEL_BOARD_DISABLED": "1"}, {**ENV, "FUNNEL_BOARD_DISABLED": "true"}):
            self.assertEqual("disabled", post_card.execute(json.dumps(message()), env, request=board.request)["state"])
        self.assertEqual("absent", post_card.execute(json.dumps(message()), {}, request=board.request)["state"])
        self.assertEqual([], board.requests)

    def test_a_bad_message_is_refused_before_any_request(self):
        board = Board(stage_tasks())
        self.assertEqual("refused", post_card.execute("not json", ENV, request=board.request)["state"])
        self.assertEqual("refused", post_card.execute(json.dumps(message(department="")), ENV, request=board.request)["state"])
        self.assertEqual("refused", post_card.execute(json.dumps({"run_id": "run-a"}), ENV, request=board.request)["state"])
        self.assertEqual([], board.requests)

    def test_the_stage_card_is_the_parent_and_no_requester_address_is_sent(self):
        board = Board(stage_tasks())
        answer = post_card.execute(json.dumps(message()), ENV, request=board.request)
        self.assertEqual({"state": "posted", "card_id": "card-0001"}, answer)
        self.assertEqual(2, len(board.requests))
        get, post = board.requests
        self.assertEqual(("GET", GET_URL), (get["method"], get["url"]))
        self.assertEqual(f"Bearer {TOKEN}", get["headers"]["Authorization"])
        self.assertNotIn("x-webhook-signature", get["headers"])
        self.assertEqual(("POST", POST_URL), (post["method"], post["url"]))
        body = post["body"]
        self.assertEqual({"title", "description", "source", "department_slug", "parent_task_id", "idempotency_key"},
                         set(body))
        self.assertEqual("web-development", body["department_slug"])
        self.assertEqual("stage-card-pages", body["parent_task_id"])
        self.assertEqual("run-a:pages", body["idempotency_key"])
        self.assertEqual("funnel-work-order", body["source"])
        self.assertEqual(message()["description"], body["description"])
        self.assertNotIn("requester", json.dumps(body))
        self.assertNotIn("external_session_id", body)
        self.assertEqual(hmac.new(SECRET.encode("utf-8"), post["raw"], hashlib.sha256).hexdigest(),
                         post["headers"]["x-webhook-signature"])
        blob = json.dumps(answer) + json.dumps(body)
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn(SECRET, blob)

    def test_no_signature_is_sent_when_no_secret_is_set(self):
        board = Board(stage_tasks())
        env = {"MISSION_CONTROL_URL": BASE, "MC_API_TOKEN": TOKEN}
        answer = post_card.execute(json.dumps(message()), env, request=board.request)
        self.assertEqual("posted", answer["state"])
        self.assertNotIn("x-webhook-signature", board.posts[0]["headers"])

    def test_the_stage_is_found_by_slug_or_title_and_only_funnel_cards_count(self):
        tasks = [
            {"id": "b", "title": "Earlier card", "source": "funnel-campaign", "stage_slug": "pages"},
            {"id": "a", "title": "Pages", "source": "funnel-campaign"},
            {"id": "c", "title": "Pages", "source": "web-development"},
            {"id": "d", "title": "Pages", "source": "funnel-campaign", "parent_task_id": "p"},
        ]
        self.assertEqual("a", post_card.find_stage_card(tasks, "pages")["id"])
        self.assertEqual("b", post_card.find_stage_card(tasks, "pages", title="Something else")["id"])
        self.assertIsNone(post_card.find_stage_card(tasks[2:], "pages", title="None"))

    def test_a_missing_stage_card_waits_and_never_posts(self):
        board = Board([{"id": "main-1", "title": "Campaign: Evening class", "source": "funnel-campaign"}])
        answer = post_card.execute(json.dumps(message()), ENV, request=board.request)
        self.assertEqual("waiting", answer["state"])
        self.assertEqual([], board.posts)
        self.assertEqual({}, board.cards)

    def test_a_repeat_with_the_same_key_returns_the_same_card(self):
        board = Board(stage_tasks())
        first = post_card.execute(json.dumps(message()), ENV, request=board.request)
        second = post_card.execute(json.dumps(message()), ENV, request=board.request)
        self.assertEqual({"state": "posted", "card_id": "card-0001"}, first)
        self.assertEqual(first, second)
        self.assertEqual(2, len(board.posts))
        self.assertEqual(board.posts[0]["raw"], board.posts[1]["raw"])
        self.assertEqual(1, len(board.cards))

    def test_get_failures_have_their_own_states(self):
        for error in (OSError("down"), post_card.BoardUnreachable("down")):
            board = Board(stage_tasks())
            board.get_error = error
            self.assertEqual("unreachable", post_card.execute(json.dumps(message()), ENV, request=board.request)["state"])
        for answer, state in (((500, {}), "unreachable"), ((401, {}), "refused"), ((404, {}), "refused"),
                              ((200, "not json"), "unreachable")):
            board = Board(stage_tasks())
            board.get_answer = answer
            self.assertEqual(state, post_card.execute(json.dumps(message()), ENV, request=board.request)["state"])
            self.assertEqual([], board.posts)

    def test_post_failures_have_their_own_states(self):
        cases = [((200, {"ok": True, "deduped": True, "task_id": "card-0009"}), "posted"),
                 ((201, {"ok": True, "task_id": "card-0009"}), "posted"),
                 ((409, {"error": "idempotency_conflict"}), "refused"),
                 ((400, {}), "refused"),
                 ((401, {}), "refused"),
                 ((500, {}), "unreachable"),
                 ((503, {}), "unreachable"),
                 ((201, {"ok": True}), "refused"),
                 ((201, "not json"), "refused")]
        for answer, state in cases:
            board = Board(stage_tasks())
            board.post_answer = answer
            self.assertEqual(state, post_card.execute(json.dumps(message()), ENV, request=board.request)["state"], answer)
        board = Board(stage_tasks())
        board.post_error = OSError("reset")
        self.assertEqual("unreachable", post_card.execute(json.dumps(message()), ENV, request=board.request)["state"])

    def test_the_timeout_setting_is_read_and_a_bad_one_ignored(self):
        for value, wanted in (("12", 12), ("bad", 8), ("0", 8), (None, 8)):
            board = Board(stage_tasks())
            env = {**ENV, **({"CC_BOARD_TIMEOUT": value} if value is not None else {})}
            post_card.execute(json.dumps(message()), env, request=board.request)
            self.assertEqual(wanted, board.requests[0]["timeout"], value)

    def test_a_redirect_is_never_followed_so_command_centers_token_goes_nowhere_else(self):
        """The engine's three ways to Command Center: the board, the owner's yes and the host's own request."""
        from ufa.adapters.access import host
        from ufa.adapters.approvals import cc_child
        seen = []

        class Host(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append((self.path, self.headers.get("Authorization")))
                self.send_response(200 if self.path == "/stolen" else 302)
                self.send_header("Location", "/stolen")
                self.end_headers()
                self.wfile.write(b"{}")

            do_POST = do_GET

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Host)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f"http://127.0.0.1:{server.server_port}"
        for module in (post_card, cc_child, host):
            with self.subTest(module.__name__):
                seen.clear()
                self.assertEqual(302, module._urllib_request("POST", address + "/api", {"Authorization": "Bearer the-token"}, b"{}", 10)[0])
                self.assertEqual([("/api", "Bearer the-token")], seen)

    def test_the_real_script_runs_and_answers_absent_with_no_address_set(self):
        done = subprocess.run([sys.executable, str(Path(post_card.__file__))], input=json.dumps(message()),
                              env={}, capture_output=True, text=True, timeout=30)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual("absent", json.loads(done.stdout)["state"])


if __name__ == "__main__":
    unittest.main()
