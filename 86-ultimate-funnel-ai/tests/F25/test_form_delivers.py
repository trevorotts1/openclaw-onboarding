"""A page whose pop-up form would reach nobody is never installed or published."""
from __future__ import annotations

import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
for entry in (str(HERE.parents[1]), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from _world import World  # noqa: E402
from ufa.experiments.finish import finish  # noqa: E402
from ufa.releases.restore import recovery  # noqa: E402

DELIVERY = (HERE.parents[2] / "shared-utils/signature_launch/design/native_form_delivery.js").read_text(encoding="utf-8")
FORM = "https://api.leadconnectorhq.com/widget/form/form-1"
OURS = {"ok": True, "status": 200, "body": '{"formPayload":{"locationId":"location-a"}}'}
ELSEWHERE = {"ok": True, "status": 200, "body": '{"formPayload":{"locationId":"location-b"}}'}
GONE = {"ok": False, "status": 404, "body": ""}
UNREAD = {"ok": False, "status": None, "body": ""}


def page(*, form_id=' data-form-id="form-1"', script=DELIVERY):
    return ('<style>.hero{color:#112233}</style>\n<section id="hero"><h1>Evening class for solo owners</h1>'
            '<p>Outline your book in one evening.</p><button data-sl-popup-open="sl-interest">Save my seat</button></section>\n'
            f'<div class="sl-popup-overlay" id="sl-interest-overlay"{form_id} hidden><form class="sl-popup-form" id="sl-interest-form">'
            f'<input name="email"></form></div>\n<script>\n{script}\n</script>')


def front_door(request, timeout=None):
    """Convert & Flow's own web address: a request under the name of Python itself is refused (403, error code 1010)."""
    address = getattr(request, "full_url", request)
    if not hasattr(request, "get_header") or not request.get_header("User-agent"):
        raise urllib.error.HTTPError(address, 403, "Forbidden", {}, io.BytesIO(b"error code: 1010"))
    served = io.BytesIO(OURS["body"].encode())
    served.status = 200
    return served


def reader(answer, asked):
    def read(address):
        asked.append(address)
        if isinstance(answer, Exception):
            raise answer
        return answer
    return read


class TestTheFormDelivers(unittest.TestCase):
    def test_a_page_whose_form_reaches_nobody_is_not_installed(self):
        for name, code, answer, state, failure, said in (
                ("nothing hands the entries on", page(script="/* the popup only */"), OURS, "refused", "missing_prerequisite", "reaches nobody"),
                ("no form is named", page(form_id=""), OURS, "refused", "missing_prerequisite", "reaches nobody"),
                ("the form is gone", page(), GONE, "refused", "missing_prerequisite", "the form it names is not in this Convert & Flow account"),
                ("the form is another account's", page(), ELSEWHERE, "refused", "missing_prerequisite", "the form it names is not in this"),
                ("the form cannot be read", page(), UNREAD, "failed", "unavailable", "nobody knows yet"),
                ("the reading breaks", page(), OSError("no line"), "failed", "unavailable", "nobody knows yet")):
            with self.subTest(name), World() as w:
                w.module.page_read = reader(answer, [])
                w.seed_page_revision(code)
                res = w.module.handle(w.install_ask())
                self.assertEqual((state, failure), (res["state"], res["failure_code"]), res["message"])
                self.assertIn(said, res["message"])
                self.assertNotIn("form-1", res["message"], "an owner knows a form by its name, never by its number")
                self.assertEqual([], w.recipe_calls(), "nothing is made in the account")

    def test_a_page_whose_form_is_in_the_account_is_installed(self):
        with World() as w:
            asked = []
            w.module.page_read = reader(OURS, asked)
            w.seed_page_revision(page())
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual([FORM], asked)

    def test_the_box_s_own_readers_get_past_the_front_door(self):
        for own in (finish, recovery):
            with self.subTest(own.__name__), World() as w, mock.patch("urllib.request.urlopen", front_door):
                w.module.page_read = own._http_get
                w.seed_page_revision(page())
                res = w.module.handle(w.install_ask())
                self.assertEqual("done", res["state"], res["message"])

    def test_a_form_deleted_after_the_install_stops_the_publish(self):
        for answer, state in ((GONE, "refused"), (OURS, "done")):
            with self.subTest(state), World() as w:
                w.seed_page_revision(page())
                w.seed_installed(page(), page_id="page-1")
                w.approve_publish()
                w.module.page_read = reader(answer, [])
                res = w.module.handle(w.publish_ask(revision=1, page_id="page-1"))
                self.assertEqual(state, res["state"], res["message"])
                self.assertEqual("done" == state, any(r["op"] == "require_publish" for r in w.fake.requests))


if __name__ == "__main__":
    unittest.main()
