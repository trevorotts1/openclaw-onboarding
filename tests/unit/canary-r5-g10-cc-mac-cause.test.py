#!/usr/bin/env python3
"""canary-r5-g10-cc-mac-cause.test.py — G10 tenant honesty + snapshot verdicts.

Roll-5 Mac evidence (2026-12-11): degraded phases mdContentSynced(6d),
deptRuntimeParity(6e2), tenantReadiness with all three stamps dated
2026-12-10 (pre-F3 installer run). Against a redacted snapshot copy of the
real Mac state, current (post-F3) code gives: 6d rc=0, 6e2 PASS
(52 checked, 0 mismatches, roster_model=consolidation-receipt), tenant
FAIL. Tenant root cause measured live: loopback and public both answer
401 {"error":"Unauthorized"}; the running pm2 process's MC_API_TOKEN
differs from .env.local (hash-compared in-process, values never printed).
The receipt must name that cause (stale live token, reload via
atomic-deploy) instead of a bare "Unauthorized", and must stay fail-closed.

Run: python3 tests/unit/canary-r5-g10-cc-mac-cause.test.py
"""
import importlib.util
import io
import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SKILL32 = ROOT / "32-command-center-setup" / "scripts"
_spec = importlib.util.spec_from_file_location(
    "verify_tenant_readiness_g10", SKILL32 / "verify-tenant-readiness.py")
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

HOST, PORT, TOKEN = "client.invalid", "4123", "fixture-only-token"
ENV = {"MC_TENANT_ID": "tenant", "MC_COMPANY_ID": "fixture", "MC_INSTALLATION_ID": "install",
       "MC_TENANT_PUBLIC_URL": "https://" + HOST, "MC_API_TOKEN": TOKEN, "DASHBOARD_PORT": PORT}
READY = {"ready": True, "missing": [], "tenantId": "tenant", "companyId": "fixture",
         "installationId": "install", "host": HOST, "kind": "self", "protocol": "interview.v1"}


class Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Box:
    def __init__(self, public="unauthorized", local=(200, READY)):
        self.public, self.local, self.calls = public, local, []

    def open(self, opener, request, data=None, timeout=None):
        import http.client

        url = request.full_url
        self.calls.append(url)

        def err(code, body=b""):
            msg = http.client.HTTPMessage()
            return urllib.error.HTTPError(url, code, "x", msg, io.BytesIO(body))

        if url.startswith("https://"):
            if self.public == "unauthorized":
                raise err(401, json.dumps({"error": "Unauthorized"}).encode())
            raise AssertionError(url)
        if url == "http://127.0.0.1:%s/api/auth/tenant-ready" % PORT:
            code, body = self.local
            if code != 200:
                raise err(code, json.dumps(body).encode())
            return Resp(json.dumps(body).encode())
        raise AssertionError(url)


def verify_with(box):
    with mock.patch.object(urllib.request.OpenerDirector, "open",
                           lambda self, request, data=None, timeout=None: box.open(self, request, data, timeout)):
        return V.verify({"companyId": "fixture"}, ENV)


class TenantStaleTokenHonesty(unittest.TestCase):
    def test_loopback_401_names_stale_token_cause_and_still_fails(self):
        receipt = verify_with(Box(local=(401, {"error": "Unauthorized"})))
        self.assertFalse(receipt["ready"], receipt)
        self.assertTrue(
            any("token mismatch" in m and "atomic-deploy" in m for m in receipt["missing"]),
            receipt)
        self.assertEqual(receipt.get("probe"), "loopback", receipt)

    def test_correct_token_still_passes_exact_identity(self):
        receipt = verify_with(Box())
        self.assertEqual((receipt["ready"], receipt["missing"]), (True, []), receipt)

    def test_loopback_503_refusal_keeps_receiver_names_no_token_story(self):
        body = dict(READY, ready=False, missing=["persona_company_context_or_catalog"])
        receipt = verify_with(Box(local=(503, body)))
        self.assertFalse(receipt["ready"], receipt)
        self.assertTrue(any("persona_company_context_or_catalog" in m for m in receipt["missing"]), receipt)
        self.assertFalse(any("token mismatch" in m for m in receipt["missing"]), receipt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
