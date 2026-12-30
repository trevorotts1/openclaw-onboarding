"""Each public-page Publish failure gets its own reason; only a served-code mismatch says press Publish."""
import contextlib
import unittest
from unittest.mock import patch
from urllib.error import URLError

from crm import publication
from crm.journal import InstallationBlocked
from crm.tests import test_hand_page_publish as hand

NEXT = ("The CRM shows the page as published, so do not press Publish again; wait two minutes, press Retry in "
        "Command Center, and if it stops here again send this to your operator.")


class PublicationReasonTests(unittest.TestCase):
    def setUp(self):
        self.h = hand.HandPagePublishTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.h.yes()

    def refusal(self, words=None):
        with self.assertRaises(InstallationBlocked) as raised:
            self.h.step()
        message = str(raised.exception)
        if words is not None:
            self.assertIn(words, message)
        return message

    def test_record_without_page_version_refuses_cleanly_naming_page_version(self):
        record = {key: value for key, value in hand.record().items() if key != "pageVersion"}
        self.h.editor(replies=[(200, record)])
        message = self.refusal("pageVersion")
        self.assertIn("the saved page record has no pageVersion", message)
        self.assertNotIn("press Publish", message)

    def test_direct_page_record_without_page_version_still_refuses_cleanly(self):
        record = {key: value for key, value in hand.record().items() if key != "pageVersion"}
        self.h.editor()
        with patch.object(publication, "_page_records", lambda *_: [record]):
            message = self.refusal("pageVersion")
        self.assertIn("the saved page record has no pageVersion", message)

    def test_served_page_without_the_approved_code_says_press_publish(self):
        self.h.editor()
        self.h.served = hand.CODE.replace("ZX1", "OLD9")
        message = self.refusal("press Publish")
        self.assertIn("does not serve exactly the approved text button and code yet", message)

    def test_timeout_or_connection_failure_names_connection_without_press_publish(self):
        for case in ("transport down", "public raises timeout"):
            with self.subTest(case):
                self.h.editor()
                if case == "transport down":
                    self.h.served = URLError("connection refused")
                    watch = contextlib.nullcontext()
                else:
                    watch = patch.object(publication, "_public", side_effect=TimeoutError("timed out"))
                with watch:
                    message = self.refusal()
                self.assertIn("connection", message.lower())
                self.assertIn("timed out", message.lower())
                self.assertNotIn("press Publish, then press Retry", message)
                self.assertIn(NEXT, message)

    def test_non_200_status_names_the_status_without_press_publish(self):
        for status in (404, 503):
            with self.subTest(status):
                self.h.editor()
                self.h.served = hand.refused(status)
                message = self.refusal(f"HTTP status {status}")
                self.assertNotIn("press Publish, then press Retry", message)
                self.assertIn(NEXT, message)

    def test_redirect_and_non_html_answers_get_their_own_reason(self):
        self.h.editor()
        self.h.served = hand.refused(301, None)
        redirect = self.refusal("redirected with HTTP status 301")
        self.assertNotIn("press Publish, then press Retry", redirect)
        self.assertIn(NEXT, redirect)
        self.h.editor()
        self.h.served = hand.refused()
        self.h.browser_receives(hand.answer(**hand.CHECK), hand.answer(kind="application/json"))
        not_html = self.refusal("HTML document")
        self.assertNotIn("press Publish, then press Retry", not_html)
        self.assertIn(NEXT, not_html)


if __name__ == "__main__":
    unittest.main()
