#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: handoff 2 proof (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB. Covers _derive_lead_rows handoff
# 2 proof:
#   1. A saved intake receipt (ledger record) is survey submission proof: ok.
#   2. An intake case alone with no receipt is not arrival proof: unknown.
#   3. Holding an invitation id alone is not proof a message was sent:
#      unknown with proof invitation_id_present, never invitation_sent.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_handoff2_proof.py
# =============================================================================
"""Deterministic tests for handoff 2 proof in journey.py."""

from __future__ import annotations

import importlib.util
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "journey.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("journey", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


J = _load_module()

_NOW = datetime(2027, 1, 2, 0, 0, 0, tzinfo=timezone.utc)
_NOW_S = "2027-01-02T00:00:00Z"


def _lead(status="ok", source="", is_id=False):
    return {"status": status, "contact_read": status, "lead_source": source,
            "lead_source_present": bool(source), "lead_source_is_id": is_id}


class JourneyHandoff2ProofTest(unittest.TestCase):
    def _rows(self, entity, lead=None):
        ctx = {"now_s": _NOW_S, "with_leads": True,
               "leads": {entity.get("contact_id"): lead or _lead()}}
        b = J._RowBuilder(entity, _NOW, _NOW_S)
        J._derive_lead_rows(b, entity, ctx, "2027-01-01T00:00:00Z")
        return b.rows

    def _entity(self, **extra):
        base = {"journey_id": "jrn-pd-test", "contact_id": "c1", "ledger": None,
                "intake_case": None, "invitation_id": None, "job": None,
                "submission_ref": "sub-1"}
        base.update(extra)
        return base

    def _evidence(self, row):
        return json.loads(row["evidence"])

    def test_saved_intake_receipt_marks_handoff_2_ok(self):
        rec = {"job_key": "pd-test", "state": "received",
               "received_at": "2027-01-01T10:00:00Z", "meta": {}}
        rows = self._rows(self._entity(ledger=rec))
        self.assertEqual(rows[2]["state"], "ok")
        self.assertEqual(self._evidence(rows[2])["proof"], "survey_submitted")

    def test_intake_case_alone_is_not_arrival_proof(self):
        case = {"case_id": "sub-1", "kind": "missing",
                "submitted_at": "2027-01-01T10:00:00Z",
                "first_seen_at": "2027-01-01T10:00:00Z"}
        rows = self._rows(self._entity(intake_case=case))
        self.assertEqual(rows[2]["state"], "unknown")
        ev = self._evidence(rows[2])
        self.assertEqual(ev["proof"], "intake_case_only")
        self.assertEqual(ev["kind"], "missing")

    def test_invitation_id_alone_is_not_sent_proof(self):
        rows = self._rows(self._entity(invitation_id="inv-1"))
        self.assertEqual(rows[2]["state"], "unknown")
        ev = self._evidence(rows[2])
        self.assertEqual(ev["proof"], "invitation_id_present")
        self.assertTrue(ev["invitation_id_present"])

    def test_no_receipt_no_case_no_invitation_stays_unknown(self):
        rows = self._rows(self._entity())
        self.assertEqual(rows[2]["state"], "unknown")
        self.assertEqual(self._evidence(rows[2])["proof"], "no_survey_evidence")


if __name__ == "__main__":
    unittest.main()
