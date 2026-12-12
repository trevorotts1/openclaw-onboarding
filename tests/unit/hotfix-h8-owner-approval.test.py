#!/usr/bin/env python3
"""H8: request_approval sends cap_minor/currency for paid_asset_budget; selftest passes it.

Captures the POST body via a fake Command Center (no live send). Before the
hotfix: paid_asset_budget body lacks cap_minor/currency and the signature has
no such params. After: present (currency defaults USD), absent for every
other kind and when cap is 0/empty (Command Center refuses them elsewhere).
"""
import json, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared-utils" / "owner_approval"))
import owner_approval as oa  # noqa: E402

POSTS = []
class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        POSTS.append(body)
        out = json.dumps({"dry_run": True, "accepted": True, "kind": body.get("kind")}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()
    def setUp(self):
        POSTS.clear()
        os.environ.update(MISSION_CONTROL_URL=f"http://127.0.0.1:{self.srv.server_port}",
                          MC_API_TOKEN="tok_test", OWNER_APPROVAL_STATE_DIR=tempfile.mkdtemp())
    def ask(self, kind, **kw):
        oa.request_approval(kind=kind, location_id="L", action="a", object_key="k",
                            plan_sha256="a" * 64, summary="s", dry_run=True, **kw)
        return POSTS[-1]

class CapBudget(Base):
    def test_paid_asset_budget_sends_cap_and_currency(self):
        body = self.ask("paid_asset_budget", cap_minor=2500, currency="EUR")
        self.assertEqual(body.get("cap_minor"), 2500)
        self.assertEqual(body.get("currency"), "EUR")

    def test_paid_asset_budget_currency_defaults_usd(self):
        body = self.ask("paid_asset_budget", cap_minor=100)
        self.assertEqual((body.get("cap_minor"), body.get("currency")), (100, "USD"))

    def test_no_cap_means_no_fields(self):
        for kind in ("publish", "plan_build"):
            body = self.ask(kind)
            self.assertNotIn("cap_minor", body); self.assertNotIn("currency", body)
        body = self.ask("paid_asset_budget")
        self.assertNotIn("cap_minor", body); self.assertNotIn("currency", body)

    def test_selftest_passes_cap_for_paid_kind_only(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "oa_selftest", ROOT / "shared-utils" / "owner_approval_selftest.py")
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        mod.ask_one_kind("paid_asset_budget")
        paid = [b for b in POSTS if b.get("kind") == "paid_asset_budget"][-1]
        self.assertEqual((paid.get("cap_minor"), paid.get("currency")), (100, "USD"))
        mod.ask_one_kind("publish")
        pub = [b for b in POSTS if b.get("kind") == "publish"][-1]
        self.assertNotIn("cap_minor", pub); self.assertNotIn("currency", pub)

if __name__ == "__main__":
    unittest.main(verbosity=2)
