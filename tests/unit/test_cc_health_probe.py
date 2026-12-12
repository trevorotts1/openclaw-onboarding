#!/usr/bin/env python3
"""Stub-CC proof for the two onboarding health reads (C18).

Stub discriminates paths like a real CC behind its tenant gate:
  GET /            -> 403 (needs Authorization: Bearer <MC_API_TOKEN>)
  GET /api/health  -> 200 {"status":"ok"} (container-local, unauthenticated)

Before: _check_cc_health fallback read http://localhost:3000/api/health
(wrong host, wrong port) -> False on a healthy :4000 CC.
After:  it delegates to hc_cc_health (127.0.0.1:$CC_PORT/api/health) -> pass,
and the receipt detail records the probed URL + status.

Run: python3 tests/unit/test_cc_health_probe.py   (stdlib only)
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
os.environ["OPENCLAW_PLATFORM"] = os.environ.get("OPENCLAW_PLATFORM", "mac")
import fleet_refresh_runner as fr  # noqa: E402


class StubCC(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health":
            body = json.dumps({"status": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def log_message(self, *a):
        pass


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), StubCC)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["CC_PORT"] = str(port)
    cc_dir = REPO / "shared-utils"  # any existing dir satisfies the probe guard
    try:
        # The bare "/" read is the phantom-403 class (degraded-looking).
        import urllib.request
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
            code_root = 200
        except urllib.error.HTTPError as e:
            code_root = e.code
        assert code_root == 403, f"stub GET / -> {code_root}, want 403 (degraded before)"

        # hc_cc_health: correct container-local read, receipt names URL+status.
        r = fr.hc_cc_health({"cc_dir": str(cc_dir)}, times=1, wait=0)
        assert r["status"] == "pass", r
        assert f"http://127.0.0.1:{port}/api/health" in r["detail"], r
        assert "200" in r["detail"], r

        # _check_cc_health fallback now delegates (was localhost:3000 -> False).
        # Stub pm2 to raise so the fallback decides (host pm2 may exist).
        import subprocess
        _real_run = fr.subprocess.run
        def _fake_run(args, **kw):
            if args and args[0] == "pm2":
                raise FileNotFoundError("pm2 stubbed out")
            return _real_run(args, **kw)
        fr.subprocess.run = _fake_run
        try:
            assert fr._check_cc_health({"cc_dir": str(cc_dir)}) is True
        finally:
            fr.subprocess.run = _real_run
    finally:
        srv.shutdown()
    print("PASS test_cc_health_probe: stub / -> 403, /api/health -> 200 recorded; "
          "_check_cc_health fallback delegates to hc_cc_health")


if __name__ == "__main__":
    main()
