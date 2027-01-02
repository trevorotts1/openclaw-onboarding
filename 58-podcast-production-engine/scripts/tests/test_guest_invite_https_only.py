#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: guest_invite.py private link over https
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network: the invitation webhook post is exercised
# against a fake opener. Proves the private-link hand-off refuses plain http
# and any other scheme, and posts only to an https address.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_https_only.py
# =============================================================================
"""A private invitation link is posted only to an https webhook address."""

import importlib.util
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "guest_invite.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("guest_invite", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GI = _load_module()
BODY = {"contact_id": "ct-1", "invitation_id": "inv-1",
        "link": "https://center.example.invalid/guest/token",
        "show_name": "Fixture Show", "host_name": "Host",
        "deadline": "2027-01-08 12:00:00"}


class _Response:
    status = 200

    def read(self):
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class HttpsOnlyPostTests(unittest.TestCase):
    def test_plain_http_is_refused_before_any_post(self):
        with mock.patch.object(urllib.request, "build_opener") as opener:
            with self.assertRaises(GI.InviteError) as ctx:
                GI._post_invitation("http://hook.example.invalid/invite", BODY,
                                    "podcast_guest_invite_hook_url")
            self.assertIn("https", str(ctx.exception))
            opener.assert_not_called()

    def test_other_schemes_are_refused(self):
        for url in ("ftp://hook.example.invalid/invite", "hook.example.invalid/invite",
                    "https://", "http://"):
            with self.assertRaises(GI.InviteError, msg=url):
                GI._post_invitation(url, BODY, "podcast_roundtable_invite_hook_url")

    def test_https_post_goes_out(self):
        opener = mock.MagicMock()
        opener.open.return_value = _Response()
        with mock.patch.object(urllib.request, "build_opener", return_value=opener):
            GI._post_invitation("https://hook.example.invalid/invite", BODY,
                                "podcast_guest_invite_hook_url")
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        self.assertTrue(request.full_url.startswith("https://"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
