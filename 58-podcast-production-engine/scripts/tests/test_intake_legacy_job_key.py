#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: intake legacy job key duplicate check
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway ledger,
# job-index and job database under a temp directory. Proves a repeat of a
# survey stored under the pre-change job key is a duplicate when the stored
# invitation and product match, and still makes its own job when either
# differs (stored absent product reads as basic).
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_legacy_job_key.py
# =============================================================================
"""A repeated survey stored under the older job key is the same job."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


IH = _load("intake_handler", _WEBHOOK / "intake_handler.py")

LOC = "LOC0000000000000000abcd"
INV_Q4_2027 = "2027-01-01T10:00:00Z"
INV_Q1_2027 = "2027-02-02T10:00:00Z"


class LegacyJobKeyDuplicateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="intake-legacy-key-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": str(self.root / "podcast-engine.db"),
            "PODCAST_ENGINE_STATE_DIR": str(self.root / "engine-state"),
            "PODCAST_LEDGER_DIR": str(self.root / "intake-ledger"),
            "PODCAST_JOBINDEX_DIR": str(self.root / "job-index"),
        })
        self.lock.start()
        self.addCleanup(self.lock.stop)
        self.tables = IH.mapper.load_tables()
        self.cfg = {"expected_location_id": LOC, "test_contact_id": "",
                    "route_id": "podcast-intake-fixture",
                    "base": str(self.root / "base"), "mode": "no-flow"}

    def _body(self, **over):
        data = {
            "mode": "Interview Style Podcast",
            "style": "Counter Intuitive (challenge the obvious)",
            "contactId": "CNTlegacykeytest0001", "locationId": LOC,
            "podcastId": "pb-77", "firstName": "Dana", "show_name": "Quiet Edge",
            "host_name": "Dana", "q1": "Silence is the strategy.",
            "podcast_interview_smiq": "I disclose the AI assist up front.",
            "product": "Join the host in my own voice",
            "invitation_id": INV_Q4_2027,
        }
        data.update(over)
        return {"data": data}

    def _canonical(self, body):
        return IH.mapper.map_payload(
            body, self.tables, expected_location_id=LOC)["canonical"]

    def _keys(self, body):
        canonical = self._canonical(body)
        new_key, err = IH.job_key.compute_job_key(canonical)
        legacy_key, legacy_err = IH.job_key.legacy_job_key(canonical)
        self.assertIsNone(err)
        self.assertIsNone(legacy_err)
        return canonical, new_key, legacy_key

    def test_repeat_of_an_older_survey_is_a_duplicate_under_the_legacy_key(self):
        body = self._body()
        canonical, new_key, legacy_key = self._keys(body)
        self.assertNotEqual(new_key, legacy_key)
        IH.ledger.claim(legacy_key, canonical, state="received", base=self.cfg["base"])
        verdict = IH.handle(body, dict(self.cfg), self.tables)
        self.assertEqual(verdict.get("status"), "duplicate", verdict)
        self.assertEqual(verdict.get("job"), legacy_key)
        self.assertEqual(verdict.get("delivery_count"), 2)
        self.assertIsNone(IH.ledger.read_record(new_key, self.cfg["base"]),
                          "no second ledger record under the new key")
        record = IH.ledger.read_record(legacy_key, self.cfg["base"])
        self.assertEqual(record["attempts"]["delivery_count"], 2)

    def test_stored_absent_product_reads_as_basic(self):
        body = self._body(product="basic")
        canonical, new_key, legacy_key = self._keys(body)
        self.assertNotEqual(new_key, legacy_key)
        stored = dict(canonical)
        stored.pop("product", None)
        IH.ledger.claim(legacy_key, stored, state="received", base=self.cfg["base"])
        verdict = IH.handle(body, dict(self.cfg), self.tables)
        self.assertEqual(verdict.get("status"), "duplicate", verdict)
        self.assertEqual(verdict.get("job"), legacy_key)
        self.assertIsNone(IH.ledger.read_record(new_key, self.cfg["base"]))

    def test_different_invitation_or_product_still_makes_its_own_job(self):
        stored_body = self._body()
        stored_canonical, _new_key, legacy_key = self._keys(stored_body)
        cases = (
            ("different product", stored_canonical,
             self._body(product="basic")),
            ("different invitation", stored_canonical,
             self._body(invitation_id=INV_Q1_2027)),
            ("stored had no invitation", dict(stored_canonical, invitation_id=None),
             stored_body),
        )
        for index, (label, stored_payload, incoming) in enumerate(cases):
            with self.subTest(label):
                base = str(self.root / ("base-%d" % index))
                IH.ledger.claim(legacy_key, stored_payload, state="received", base=base)
                canonical, new_key, _legacy = self._keys(incoming)
                self.assertNotEqual(new_key, legacy_key)
                cfg = dict(self.cfg, base=base)
                verdict = IH.handle(incoming, cfg, self.tables)
                self.assertNotEqual(verdict.get("status"), "duplicate", verdict)
                self.assertEqual(verdict.get("job"), new_key)
                self.assertIsNotNone(IH.ledger.read_record(new_key, base))


if __name__ == "__main__":
    unittest.main(verbosity=2)
