"""A page whose pop-up form would reach nobody is never installed or published."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
for entry in (str(HERE.parents[1]), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from _world import World  # noqa: E402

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
                ("the form is gone", page(), GONE, "refused", "missing_prerequisite", "form-1 is not in this Convert & Flow account"),
                ("the form is another account's", page(), ELSEWHERE, "refused", "missing_prerequisite", "form-1 is not in this"),
                ("the form cannot be read", page(), UNREAD, "failed", "unavailable", "nobody knows yet"),
                ("the reading breaks", page(), OSError("no line"), "failed", "unavailable", "nobody knows yet")):
            with self.subTest(name), World() as w:
                w.module.page_read = reader(answer, [])
                w.seed_page_revision(code)
                res = w.module.handle(w.install_ask())
                self.assertEqual((state, failure), (res["state"], res["failure_code"]), res["message"])
                self.assertIn(said, res["message"])
                self.assertEqual([], w.recipe_calls(), "nothing is made in the account")

    def test_a_page_whose_form_is_in_the_account_is_installed(self):
        with World() as w:
            asked = []
            w.module.page_read = reader(OURS, asked)
            w.seed_page_revision(page())
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual([FORM], asked)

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
