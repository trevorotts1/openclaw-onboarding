#!/usr/bin/env python3
"""PD-929: pin the client-facing email-election wording to ONE wording.

SUPERSEDED SHAPE: there is one question file now (R57/U46). The email
election row lives in `pages/questions.json` -- a hidden tick-derived
toggle with no `help` text of its own -- and the hosted projection serves
exactly that row. The two old banks that used to carry a second (stale)
wording are deleted, so there is no bank leg left to agree: the contract
row and the projected hosted row must be the same row, and the retired
PD-911 sentence must survive in neither.

Run: python3 test/test_email_help_contract_agreement.py
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP / "payload"))

import build_questions_payload as bqp  # noqa: E402

QUESTION_ID = "want_email_sequences"


class TestEmailHelpAgreement(unittest.TestCase):
    """The contract row and the projected hosted row are one row."""

    def _contract_row(self) -> dict:
        contract = json.loads((APP / "pages" / "questions.json")
                              .read_text(encoding="utf-8"))
        return next(q for q in contract["questions"]
                    if q.get("id") == QUESTION_ID)

    def _projected_row(self) -> dict:
        """Exactly what the hosted session serves: the route the bridge runs."""
        specs, _empty, store_target = bqp.load_specs(bqp._project_root(HERE))
        payload = bqp.build_curated_payload(
            "PD929", specs, [QUESTION_ID], store_target)
        return next(q for q in payload["questions"] if q["id"] == QUESTION_ID)

    def test_contract_and_projection_agree(self):
        contract = self._contract_row()
        projected = self._projected_row()
        for key in ("prompt", "storeOn", "allowed_values", "required"):
            self.assertEqual(projected.get(key), contract.get(key), key)
        # Neither source carries help text for this tick row; a help
        # string that exists in only one place is how PD-929 started.
        self.assertEqual(projected.get("help"), contract.get("help"))

    def test_old_opt_in_sentence_is_gone_everywhere(self):
        """The exact sentence PD-911 retired must not survive in any source
        the hosted route can reach."""
        old = "opt-in delivery option"
        for label, row in (("contract", self._contract_row()),
                           ("projected hosted payload", self._projected_row())):
            self.assertNotIn(old, json.dumps(row),
                             f"the retired sentence is still served by: {label}")

    def test_projected_hosted_help_equals_contract(self):
        """The end of the route: what the client is actually shown."""
        contract = self._contract_row()
        projected = self._projected_row()
        self.assertEqual(projected.get("help"), contract.get("help"),
                         "the hosted session serves different help than the contract")
        self.assertEqual(projected.get("prompt"), contract.get("prompt"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
