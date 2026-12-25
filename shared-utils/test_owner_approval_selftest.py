#!/usr/bin/env python3
"""K1 selftest tests: every kind through the real helper, dry, against a fake Command Center.

Fails on origin/main (no owner_approval_selftest.py, and owner_approval.request_approval
has no dry_run). Passes after WS15 item 3.

  HOME=$(mktemp -d) python3 -I -m unittest shared-utils/test_owner_approval_selftest.py -v
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "owner_approval"))
import owner_approval as oa  # noqa: E402

STATE = {"posts": [], "reply": (200, {"dry_run": True, "accepted": True, "kind": "publish"})}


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
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw or b"{}")
        STATE["posts"].append((self.path, body, self.headers.get("Authorization")))
        self._send(*STATE["reply"])

    def do_GET(self):
        self._send(404, {})


class Base(unittest.TestCase):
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
        STATE["posts"] = []
        STATE["reply"] = (200, {"dry_run": True, "accepted": True, "kind": "publish"})


def selftest_module():
    spec = importlib.util.spec_from_file_location(
        "owner_approval_selftest", HERE / "owner_approval_selftest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DryHelper(Base):
    def test_dry_run_sends_dry_flag_and_creates_no_state(self):
        rec = oa.request_approval(kind="publish", location_id="L", action="a", object_key="k",
                                  plan_sha256="a" * 64, summary="s", dry_run=True)
        self.assertTrue(rec["dry_run"])
        self.assertTrue(rec["accepted"])
        self.assertEqual(len(STATE["posts"]), 1)
        path, body, auth = STATE["posts"][0]
        self.assertEqual(path, "/api/approval-requests")
        self.assertIs(body["dry_run"], True)
        self.assertEqual(body["kind"], "publish")
        self.assertTrue(auth.startswith("Bearer "))
        self.assertEqual(os.listdir(self.tmp), [], "a dry run writes no state file")

    def test_a_refused_dry_run_is_not_accepted(self):
        STATE["reply"] = (400, {"error": "unknown_field", "detail": "dry_run_extra"})
        with self.assertRaises(oa.ApprovalHTTPError) as cm:
            oa.request_approval(kind="publish", location_id="L", action="a", object_key="k",
                                plan_sha256="a" * 64, summary="s", dry_run=True)
        self.assertEqual(cm.exception.code, 400)
        self.assertIn("unknown_field", cm.exception.reason)

    def test_an_older_command_center_is_named_in_plain_words(self):
        STATE["reply"] = (400, {"error": "invalid_kind", "detail": "plan_build|publish"})
        for dry in (True, False):
            with self.assertRaises(oa.ApprovalHTTPError) as cm:
                oa.request_approval(kind="copy", location_id="L", action="a", object_key="k",
                                    plan_sha256="a" * 64, summary="s", dry_run=dry)
            self.assertIn("Command Center is an older version", str(cm.exception))
            self.assertIn("nothing was approved", str(cm.exception))


class K1(Base):
    def run_selftest(self, argv):
        mod = selftest_module()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = mod.main(argv)
        return code, out.getvalue()

    def test_every_kind_is_accepted(self):
        code, out = self.run_selftest(["--dry"])
        self.assertEqual(code, 0, out)
        self.assertEqual(len(STATE["posts"]), len(oa.KINDS), "one dry request per kind")
        for kind in oa.KINDS:
            self.assertIn(kind, out)
        self.assertIn(f"kinds={len(oa.KINDS)} accepted={len(oa.KINDS)} failed=0", out)
        for _, body, _ in STATE["posts"]:
            self.assertIs(body["dry_run"], True)

    def test_unknown_field_fails_the_selftest(self):
        STATE["reply"] = (400, {"error": "unknown_field", "detail": "sent_at"})
        code, out = self.run_selftest(["--dry"])
        self.assertEqual(code, 1, out)

    def test_invalid_kind_fails_the_selftest(self):
        STATE["reply"] = (400, {"error": "invalid_kind", "detail": "plan_build"})
        code, out = self.run_selftest(["--dry"])
        self.assertEqual(code, 1, out)

    def test_no_command_center_is_a_usage_error(self):
        os.environ.pop("MISSION_CONTROL_URL", None)
        code, _ = self.run_selftest(["--dry"])
        self.assertEqual(code, 2)

    def test_the_dash_dry_flag_is_required(self):
        code, _ = self.run_selftest([])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
