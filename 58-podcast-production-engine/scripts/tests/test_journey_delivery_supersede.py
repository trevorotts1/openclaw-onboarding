#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: delivery supersede (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# journey.py delivery record: a proven delivery row replaces the earlier
# no-proof unconfirmed row for the same job, contact and channel, so handoff 9
# keeps one true record.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_delivery_supersede.py
# =============================================================================
"""Deterministic tests for delivery row supersede in journey.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "journey.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("journey", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


J = _load_module()


class JourneyDeliverySupersedeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-delivery-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.addCleanup(self.tmp.cleanup)

    def _run(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db] + list(args))
        return code, json.loads(buf.getvalue().strip().splitlines()[-1])

    def _record(self, job, contact, channel, state, ref="", at="2027-01-01T10:00:00Z",
                checked="2027-01-01T10:05:00Z"):
        argv = ["delivery", "record", "--job-id", job, "--contact-id", contact,
                "--channel", channel, "--state", state, "--at", at,
                "--checked-at", checked]
        if ref:
            argv += ["--message-ref", ref]
        code, out = self._run(*argv)
        self.assertEqual(code, 0, out)
        return out

    def _list(self, job):
        code, out = self._run("delivery", "list", "--job-id", job)
        self.assertEqual(code, 0, out)
        return out["deliveries"]

    def test_proven_row_replaces_unconfirmed_twin(self):
        self._record("j1", "c1", "sms", "unconfirmed")
        self._record("j1", "c1", "sms", "sent", ref="msg-1")
        rows = self._list("j1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "sent")
        self.assertEqual(rows[0]["message_ref"], "msg-1")

    def test_proven_row_leaves_other_channels_and_contacts(self):
        self._record("j1", "c1", "sms", "unconfirmed")
        self._record("j1", "c1", "email", "unconfirmed")
        self._record("j1", "c2", "sms", "unconfirmed")
        self._record("j1", "c1", "sms", "sent", ref="msg-1")
        rows = self._list("j1")
        kept = sorted((r["contact_id"], r["channel"], r["state"]) for r in rows)
        self.assertEqual(kept, [
            ("c1", "email", "unconfirmed"),
            ("c1", "sms", "sent"),
            ("c2", "sms", "unconfirmed"),
        ])

    def test_proven_row_replaces_every_unconfirmed_observation_for_that_channel(self):
        self._record("j1", "c1", "sms", "unconfirmed", at="2027-01-01T10:00:00Z")
        self._record("j1", "c1", "sms", "unconfirmed", at="2027-01-01T10:01:00Z")
        self._record("j1", "c1", "sms", "delivered", ref="msg-2",
                     at="2027-01-01T10:00:00Z")
        rows = self._list("j1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "delivered")

    def test_unconfirmed_record_keeps_earlier_unconfirmed_rows_apart(self):
        self._record("j1", "c1", "sms", "unconfirmed", at="2027-01-01T10:00:00Z")
        self._record("j1", "c1", "sms", "unconfirmed", at="2027-01-01T10:01:00Z")
        rows = self._list("j1")
        self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
