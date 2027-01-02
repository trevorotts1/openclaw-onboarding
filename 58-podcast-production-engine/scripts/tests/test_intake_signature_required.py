#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: intake refuses unsigned calls
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: throwaway ledger,
# job-index and job database under a temp directory. Proves that an intake
# call with no PODCAST_INTAKE_INBOUND_SECRET set is refused (fail closed), a
# signed call with the secret set is accepted, a bad signature is refused, and
# the gateway-authenticated --trusted-gateway handoff for a registered route
# still runs without the HMAC header.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_signature_required.py
# =============================================================================
"""Intake with no signing secret set is refused unless it is the trusted gateway handoff."""

import contextlib
import hmac
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "intake_handler", str(_WEBHOOK / "intake_handler.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


IH = _load_module()

LOC = "LOC0000000000000000abcd"
SECRET = "fixture-intake-secret-not-real"


class IntakeSignatureRequiredTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="intake-signature-required-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base = os.path.join(self.tmp, "base")
        self.payload = os.path.join(self.tmp, "payload.json")
        env = dict(os.environ)
        for name in (IH.ENV_INBOUND_SECRET, IH.ENV_LOCATION, IH.ENV_ROUTE,
                     IH.ENV_TEST_CONTACT, IH.ENV_CONTROLLER, IH.ENV_SESSION):
            env.pop(name, None)
        env.update({
            "PODCAST_DB_PATH": os.path.join(self.tmp, "podcast-engine.db"),
            "PODCAST_LEDGER_DIR": os.path.join(self.tmp, "intake-ledger"),
            "PODCAST_JOBINDEX_DIR": os.path.join(self.tmp, "job-index"),
            IH.ENV_LOCATION: LOC,
            IH.ENV_ROUTE: "podcast-intake-fixture",
            IH.ENV_CONTROLLER: "webhooks/podcast-intake-fixture",
        })
        self._saved = {
            k: os.environ.get(k)
            for k in ("PODCAST_DB_PATH", "PODCAST_LEDGER_DIR", "PODCAST_JOBINDEX_DIR",
                      IH.ENV_LOCATION, IH.ENV_ROUTE, IH.ENV_CONTROLLER,
                      IH.ENV_SESSION, IH.ENV_INBOUND_SECRET, IH.ENV_TEST_CONTACT)
        }
        os.environ.clear()
        os.environ.update(env)

    def tearDown(self):
        os.environ.clear()
        for key, value in self._saved.items():
            if value is not None:
                os.environ[key] = value

    def _write(self, body):
        Path(self.payload).write_text(json.dumps(body), encoding="utf-8")
        return Path(self.payload).read_bytes()

    def _run(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = IH.main(args)
        return code, out.getvalue(), err.getvalue()

    def _survey(self):
        return self._write({"data": {
            "mode": "Interview Style Podcast",
            "style": "Counter Intuitive (challenge the obvious)",
            "contactId": "CNTsignaturetest0001", "locationId": LOC,
            "podcastId": "pb-77", "firstName": "Dana", "show_name": "Quiet Edge",
            "host_name": "Dana", "q1": "Silence is the strategy.",
            "podcast_interview_smiq": "I disclose the AI assist up front.",
        }})

    def test_no_secret_refuses_an_unsigned_direct_call(self):
        self._survey()
        code, out, err = self._run(["handle", "--payload", self.payload,
                                    "--base", self.base, "--mode", "no-flow"])
        self.assertEqual(code, IH.EXIT_HANDLER_ERROR)
        self.assertIn("no PODCAST_INTAKE_INBOUND_SECRET", err)
        self.assertFalse(os.path.exists(self.base),
                         "nothing is claimed, persisted or dispatched")

    def test_secret_set_refuses_a_bad_signature(self):
        self._survey()
        os.environ[IH.ENV_INBOUND_SECRET] = SECRET
        code, out, err = self._run([
            "handle", "--payload", self.payload, "--base", self.base,
            "--mode", "no-flow", "--signature", "sha256=" + "0" * 64])
        self.assertEqual(code, IH.EXIT_HANDLER_ERROR)
        self.assertIn("signature", err)

    def test_secret_set_accepts_a_signed_call(self):
        raw = self._survey()
        os.environ[IH.ENV_INBOUND_SECRET] = SECRET
        digest = hmac.HMAC(SECRET.encode("utf-8"), raw, "sha256").hexdigest()
        code, out, err = self._run([
            "handle", "--payload", self.payload, "--base", self.base,
            "--mode", "no-flow", "--json", "--signature", "sha256=" + digest])
        self.assertEqual(code, IH.EXIT_OK, err)
        verdict = json.loads(out)
        self.assertEqual(verdict["status"], "accepted")

    def test_trusted_gateway_route_runs_without_a_secret(self):
        raw = self._write({"source": "podcast-event", "event_id": "sg_gateway_1",
                           "event": "not_a_real_event", "at": "2027-01-02T01:00:00Z"})
        self.assertIsNone(os.environ.get(IH.ENV_INBOUND_SECRET))
        code, out, err = self._run([
            "handle", "--payload", self.payload, "--base", self.base,
            "--mode", "trigger-flow", "--trusted-gateway", "--json"])
        self.assertEqual(code, IH.EXIT_OK, err)
        verdict = json.loads(out)
        self.assertIn(verdict.get("status"), ("unknown", "handled", "accepted"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
