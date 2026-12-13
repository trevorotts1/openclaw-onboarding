#!/usr/bin/env python3
"""G5 provider-health: silent fallback must become a visible warning.

Fixture gateway.log lines use the real model-fetch shape:
  [provider-transport-fetch] [model-fetch] response provider=<p> api=... model=<m> status=<n> ...
Detector rule: >=3 failures same provider+class in 7d AND (successes==0
or failures>successes) fires. Plain 429 rate (no quota/billing text)
never fires. Dispatch dedupes same provider+class+model for 24h.

Run: python3 -I tests/unit/g5-provider-health.test.py
"""
import importlib.util, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "ready-check.py"
spec = importlib.util.spec_from_file_location("ready_check_g5", str(TOOL))
rc = importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)

NOW = 1765500000  # fixed "now" for window math (2025-12-11T00:00Z-ish)
DAY = 86400

def line(provider, model, status, fetch_ts, extra=""):
    # real logs carry local offset + millis: 2026-12-11T00:05:42.636-05:00
    iso = __import__("time").strftime("%Y-%m-%dT%H:%M:%S.636-05:00", __import__("time").gmtime(fetch_ts - 5 * 3600))
    return ("%s [provider-transport-fetch] [model-fetch] response provider=%s api=openai-completions "
            "model=%s status=%s elapsedMs=100 dispatcher=new %s\n" % (iso, provider, model, status, extra))

def burst(n, provider, model, status, age_h=50, extra=""):
    return "".join(line(provider, model, status, NOW - age_h * 3600 - i * 61, extra) for i in range(n))

class ProviderHealth(unittest.TestCase):
    def scan(self, text):
        return rc.scan_provider_health(text, NOW)

    def test_402_burst_fires_billing_named(self):
        f = self.scan(burst(102, "deepseek", "deepseek-flash", 402))
        self.assertEqual(len(f), 1, f)
        self.assertEqual((f[0]["provider"], f[0]["class"], f[0]["failures"], f[0]["successes"]),
                         ("deepseek", "billing", 102, 0))
        ln = rc.provider_health_line(f[0])
        self.assertIn("PROVIDER-HEALTH: deepseek", ln); self.assertIn("billing x102", ln)
        self.assertIn("box on fallback", ln); self.assertIn("since=", ln)

    def test_successes_present_no_fire(self):
        f = self.scan(burst(10, "deepseek", "deepseek-flash", 200) + burst(3, "deepseek", "deepseek-flash", 402))
        self.assertEqual(f, [], f)

    def test_failures_over_successes_fires(self):
        f = self.scan(burst(2, "deepseek", "deepseek-flash", 200) + burst(5, "deepseek", "deepseek-flash", 402))
        self.assertEqual(len(f), 1, f); self.assertEqual(f[0]["failures"], 5)

    def test_single_429_rate_no_fire(self):
        self.assertEqual(self.scan(burst(1, "agnes", "agnes-3.0-flash", 429)), [])
        # repeated plain rate-limit bursts are not quota/billing either
        self.assertEqual(self.scan(burst(9, "agnes", "agnes-3.0-flash", 429, extra="rate_limit exceeded")), [])

    def test_429_quota_fires_quota(self):
        f = self.scan(burst(4, "deepseek", "deepseek-flash", 429, extra="insufficient_quota quota exceeded"))
        self.assertEqual(len(f), 1, f); self.assertEqual(f[0]["class"], "quota")

    def test_401_burst_fires_auth(self):
        f = self.scan(burst(4, "openrouter", "some-model", 401, extra="invalid_api_key unauthorized"))
        self.assertEqual(len(f), 1, f); self.assertEqual(f[0]["class"], "auth")

    def test_old_failures_outside_window_no_fire(self):
        f = self.scan(burst(50, "deepseek", "deepseek-flash", 402, age_h=24 * 30))
        self.assertEqual(f, [], f)

    def test_dedupe_second_run_no_second_alert(self):
        f = self.scan(burst(5, "deepseek", "deepseek-flash", 402))
        tmp = Path(tempfile.mkdtemp(prefix="g5ph-state-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        sent = []
        def fake(msg):
            sent.append(msg); return True
        r1 = rc.dispatch_provider_health_alerts(f, tmp, NOW, sender=fake)
        r2 = rc.dispatch_provider_health_alerts(f, tmp, NOW + 3600, sender=fake)
        self.assertEqual(len(sent), 1, sent)
        self.assertEqual(r1[0]["alert"], "sent"); self.assertEqual(r2[0]["alert"], "suppressed-dedupe")
        self.assertIn("PROVIDER-HEALTH", sent[0])
        r3 = rc.dispatch_provider_health_alerts(f, tmp, NOW + 25 * 3600, sender=fake)
        self.assertEqual(len(sent), 2, sent); self.assertEqual(r3[0]["alert"], "sent")

    def test_cli_provider_health_exit_codes(self):
        tmp = Path(tempfile.mkdtemp(prefix="g5ph-cli-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        root = tmp / "box"; (root / "logs").mkdir(parents=True)
        env = dict(os.environ); env["READY_CHECK_PROVIDER_HEALTH_NOW"] = str(NOW); env["PATH"] = "/usr/bin:/bin"
        def run():
            r = subprocess.run([sys.executable, "-I", str(TOOL), "provider-health", "--root", str(root)],
                               capture_output=True, text=True, env=env, timeout=60)
            return r.returncode, r.stdout + r.stderr
        (root / "logs" / "gateway.log").write_text(burst(6, "deepseek", "deepseek-flash", 402))
        code, out = run()
        self.assertEqual(code, 1, out); self.assertIn("PROVIDER-HEALTH: deepseek", out); self.assertIn("billing x6", out)
        (root / "logs" / "gateway.log").write_text(burst(6, "deepseek", "deepseek-flash", 200))
        code, out = run()
        self.assertEqual(code, 0, out); self.assertIn("PROVIDER-HEALTH: ok", out)

if __name__ == "__main__":
    unittest.main(verbosity=2)
