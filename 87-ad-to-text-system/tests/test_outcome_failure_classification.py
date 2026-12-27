"""Focused offline regressions for terminal outcome failure classification."""
from __future__ import annotations

from email.message import Message
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import outcome_bridge  # noqa: E402
import outcome_invoke  # noqa: E402
import outcome_pending  # noqa: E402
import provider_feed  # noqa: E402
from crm.journal import InstallationBlocked  # noqa: E402


def _http_error(code):
    return HTTPError(
        "https://invalid.example/api/ad-to-text/events/outcomes",
        code, "error", Message(), None)


class _Read:
    def __init__(self, scope):
        self.scope = scope


class _ProducerTests(unittest.TestCase):
    def _plan(self):
        return {
            "companyId": "lab-co",
            "workspaceId": "sample",
            "locationId": "lab",
            "campaignId": "offer",
            "revision": 1,
            "goal": "qualify",
            "provider": "ghl",
            "pilot": False,
            "entryAtMs": 0,
            "answers": {},
        }

    def _run(self, producer, *, post_error=None):
        scope = {
            "campaignId": "offer",
            "locationId": "lab",
            "provider": "ghl",
            "pilot": False,
        }
        route = {
            "locationId": "lab",
            "campaignId": "offer",
            "revision": 1,
            "pilot": False,
        }
        patches = [
            patch.object(outcome_bridge, "_validate_plan",
                         return_value=(1, "qualify", {})),
            patch.object(outcome_bridge, "_approved_scope",
                         return_value=scope),
            patch.object(outcome_bridge, "_approved_route",
                         return_value=route),
            patch.object(outcome_bridge, "_producer_for",
                         return_value=("qualified", producer)),
            patch.object(outcome_bridge, "OutcomeReadAdapter", _Read),
            patch.object(outcome_bridge, "_installation",
                         return_value={"companyId": "lab-co"}),
            patch.object(outcome_bridge, "_validate_produced_event",
                         return_value={"evidenceRef": "opaque"}),
            patch.object(provider_feed, "allowed_contact", return_value=True),
            patch.object(provider_feed, "signed", return_value={}),
            patch.object(provider_feed, "verified",
                         return_value={"event": {"atMs": 1}}),
            patch.object(provider_feed, "check_event", return_value=None),
        ]
        if post_error is not None:
            patches.append(
                patch.object(provider_feed, "post", side_effect=post_error))
        for start in patches:
            start.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        return outcome_bridge.produce_outcome(
            self._plan(), contact_id="contact-a",
            conversation_id="thread-a", now_ms=1000)

    def test_producer_failure_is_terminal_and_keeps_cause(self):
        def producer(*_args, **_kwargs):
            raise RuntimeError("secret internal detail")

        with self.assertRaises(InstallationBlocked) as caught:
            self._run(producer)
        error = caught.exception
        self.assertNotIn("secret internal detail", str(error))
        self.assertIsInstance(error.__cause__, RuntimeError)
        self.assertEqual(outcome_invoke._classify(error), ("reject", "rejected"))

    def test_producer_revocation_is_terminal_and_keeps_cause(self):
        def producer(*_args, **_kwargs):
            raise _http_error(403)

        with self.assertRaises(InstallationBlocked) as caught:
            self._run(producer)
        error = caught.exception
        self.assertIsInstance(error.__cause__, HTTPError)
        self.assertEqual(outcome_invoke._classify(error), ("reject", "revoked"))

    def test_delivery_revocation_is_terminal_and_keeps_cause(self):
        def producer(*_args, **_kwargs):
            return {"eventId": "event-1"}

        with self.assertRaises(InstallationBlocked) as caught:
            self._run(producer, post_error=_http_error(403))
        error = caught.exception
        self.assertIsInstance(error.__cause__, HTTPError)
        self.assertEqual(outcome_invoke._classify(error), ("reject", "revoked"))

    def test_delivery_terminal_status_is_rejected(self):
        def producer(*_args, **_kwargs):
            return {"eventId": "event-1"}

        with self.assertRaises(InstallationBlocked) as caught:
            self._run(producer, post_error=_http_error(400))
        error = caught.exception
        self.assertEqual(outcome_invoke._classify(error), ("reject", "rejected"))

    def test_delivery_transient_status_still_defers(self):
        def producer(*_args, **_kwargs):
            return {"eventId": "event-1"}

        with self.assertRaises(InstallationBlocked) as caught:
            self._run(producer, post_error=_http_error(503))
        error = caught.exception
        self.assertEqual(outcome_invoke._classify(error), ("defer", "error"))


class _ClassifyTests(unittest.TestCase):
    def test_installation_blocked_message_is_not_a_transient_marker(self):
        for message in (
                "Trusted qualified producer failed safely (RuntimeError)",
                "Trusted provider read adapter is unavailable (RuntimeError)",
                "Trusted outcome observation is stale or outside the live window"):
            with self.subTest(message=message):
                error = InstallationBlocked(message)
                self.assertEqual(
                    outcome_invoke._classify(error), ("reject", "rejected"))

    def test_client_status_precedes_provider_error_wording(self):
        cause = HTTPError("https://provider.invalid/", 422, "calendar unavailable", None, None)
        wrapped = InstallationBlocked("Provider outcome source delivery failed safely")
        wrapped.__cause__ = cause
        for exc in (cause, wrapped):
            with self.subTest(exc=type(exc).__name__):
                self.assertEqual(outcome_invoke._classify(exc), ("reject", "rejected"))

    def test_wrapped_status_and_cause_are_used(self):
        try:
            raise _http_error(403)
        except HTTPError as cause:
            error = InstallationBlocked(
                "Provider outcome source delivery failed safely (HTTPError)")
            error.__cause__ = cause
        self.assertEqual(outcome_invoke._classify(error), ("reject", "revoked"))

        try:
            raise TimeoutError("timed out")
        except TimeoutError as cause:
            error = InstallationBlocked(
                "Trusted qualified producer failed safely (TimeoutError)")
            error.__cause__ = cause
        self.assertEqual(outcome_invoke._classify(error), ("defer", "error"))

        error = InstallationBlocked(
            "Trusted qualified producer failed safely (RuntimeError)")
        error.__cause__ = RuntimeError("unexpected")
        self.assertEqual(outcome_invoke._classify(error), ("reject", "rejected"))


class _DrainTests(unittest.TestCase):
    def _drain(self, error):
        claim = {
            "key": "row-key",
            "request": {
                "campaignId": "offer",
                "revision": 1,
                "contactId": "contact-a",
                "conversationId": "thread-a",
            },
            "attempts": 2,
        }
        settled = {}

        def settle(claim_arg, state, token, *, delay=0, now=None):
            self.assertIs(claim_arg, claim)
            settled.update(state=state, token=token, delay=delay, now=now)
            return True

        def fail(_request):
            raise error

        with patch.object(outcome_pending, "pending", return_value=[claim]), \
                patch.object(outcome_pending, "attempt", return_value=claim), \
                patch.object(outcome_pending, "settle", side_effect=settle), \
                patch.object(outcome_bridge, "handle_request", side_effect=fail):
            result = outcome_invoke.drain(limit=1, now=1000)
        return result, settled

    def test_revoked_and_terminal_failures_do_not_defer(self):
        try:
            raise _http_error(401)
        except HTTPError as cause:
            revoked = InstallationBlocked(
                "Provider read failed safely (HTTPError)")
            revoked.__cause__ = cause

        result, settled = self._drain(revoked)
        self.assertEqual(result, {"processed": 1, "results": {"row-key": "rejected"}})
        self.assertEqual(settled["state"], "rejected")
        self.assertEqual(settled["token"], "revoked")
        self.assertEqual(settled["delay"], 0)

        error = InstallationBlocked(
            "Trusted qualified producer failed safely (RuntimeError)")
        error.__cause__ = RuntimeError("unexpected")
        result, settled = self._drain(error)
        self.assertEqual(result, {"processed": 1, "results": {"row-key": "rejected"}})
        self.assertEqual(settled["state"], "rejected")
        self.assertEqual(settled["token"], "rejected")
        self.assertEqual(settled["delay"], 0)

    def test_transient_failure_still_defers(self):
        error = InstallationBlocked("Provider read failed safely (URLError)")
        error.__cause__ = ConnectionResetError("connection reset")
        result, settled = self._drain(error)
        self.assertEqual(result, {"processed": 1, "results": {"row-key": "deferred"}})
        self.assertEqual(settled["state"], "pending")
        self.assertEqual(settled["token"], "error")
        self.assertEqual(settled["delay"], outcome_invoke._retry_delay(2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
