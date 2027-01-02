#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: lead source id first (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB. Covers journey.py lead source:
# the source id (sourceId/source_id/attributionSourceId) is read before its
# label, and handoff 1 is ok only when the source id is present.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_lead_source_id.py
# =============================================================================
"""Deterministic tests for lead source id preference in journey.py."""

from __future__ import annotations

import importlib.util
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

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


class JourneyLeadSourceIdTest(unittest.TestCase):
    def test_source_id_beats_source_label(self):
        contact = {"id": "c1", "source": "Meta Ad", "sourceId": "src-123"}
        detail = J._lead_source_detail(contact)
        self.assertEqual(detail["text"], "src-123")
        self.assertTrue(detail["is_id"])
        self.assertEqual(J._lead_source_of(contact), "src-123")

    def test_source_label_only_is_not_an_id(self):
        detail = J._lead_source_detail({"id": "c1", "source": "Meta Ad"})
        self.assertEqual(detail["text"], "Meta Ad")
        self.assertFalse(detail["is_id"])

    def test_dict_source_reads_id_before_name(self):
        detail = J._lead_source_detail(
            {"attributionSource": {"id": "src-9", "name": "Meta Ad"}})
        self.assertEqual(detail["text"], "src-9")
        self.assertTrue(detail["is_id"])

    def test_leads_lookup_marks_id_presence(self):
        contacts = {
            "c1": {"id": "c1", "source": "Meta Ad", "sourceId": "src-1"},
            "c2": {"id": "c2", "source": "Meta Ad"},
        }
        with mock.patch.object(J, "_ghl_ctx", lambda loc: (object(), "")):
            with mock.patch.object(J, "_ghl_get_contact",
                                   lambda ctx, cid: (contacts[cid], "")):
                out = J._leads_lookup({"c1": "loc1", "c2": "loc1"})
        self.assertEqual(out["c1"]["lead_source"], "src-1")
        self.assertTrue(out["c1"]["lead_source_is_id"])
        self.assertEqual(out["c2"]["lead_source"], "Meta Ad")
        self.assertFalse(out["c2"]["lead_source_is_id"])

    def _handoff1(self, lead):
        entity = {"journey_id": "jrn-x", "contact_id": "c1", "ledger": None,
                  "intake_case": None, "invitation_id": None, "job": None,
                  "submission_ref": None}
        ctx = {"now_s": _NOW_S, "with_leads": True, "leads": {"c1": lead}}
        b = J._RowBuilder(entity, _NOW, _NOW_S)
        J._derive_lead_rows(b, entity, ctx, None)
        return b.rows[1]

    def test_handoff_1_ok_requires_source_id(self):
        row = self._handoff1({"status": "ok", "lead_source": "src-1",
                              "lead_source_present": True,
                              "lead_source_is_id": True})
        self.assertEqual(row["state"], "ok")

    def test_handoff_1_label_only_stays_unknown(self):
        row = self._handoff1({"status": "ok", "lead_source": "Meta Ad",
                              "lead_source_present": True,
                              "lead_source_is_id": False})
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(json.loads(row["evidence"])["proof"],
                         "lead_source_label_only")


if __name__ == "__main__":
    unittest.main()
