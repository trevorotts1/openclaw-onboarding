#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: permission scope on reserve (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, and jobs made the real way through the survey bridge
# (webhook/intake_handler.py), which passes no --show-name to create: the show
# lives in the stored canonical payload, not the job row.
#
# A voice permission may be used only for the same client, show and guest.
# The job's show is learned where the rest of the engine learns it: the stored
# payload first, then the job row, then this guest's own invitation (the show
# guest_sample_store wrote the permission from). Names that differ only in
# spacing or letter case are the same show. A job with no show anywhere is
# refused with the missing show named.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_permission_scope.py
# =============================================================================
"""Deterministic tests for the permission scope check in permission reserve."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"
if str(_WEBHOOK) not in sys.path:
    sys.path.insert(0, str(_WEBHOOK))
import intake_handler  # noqa: E402
import ledger  # noqa: E402


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_state", str(_SCRIPTS / "podcast_state.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load_module()


class PermissionScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-permission-scope-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base = Path(self.tmp) / "state"
        self.base.mkdir(mode=0o700)
        self.jobindex = str(Path(self.tmp) / "job-index")
        os.makedirs(self.jobindex, mode=0o700, exist_ok=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.env = dict(os.environ)
        self.env.update({
            "PODCAST_DB_PATH": self.db,
            "PODCAST_JOBINDEX_DIR": self.jobindex,
            "PODCAST_ENGINE_STATE_DIR": str(self.base),
            "PODCAST_LEDGER_DIR": str(self.base / "intake-ledger"),
        })
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.commit()
        conn.close()
        # The bridge subprocess and the CLI calls must all see the throwaway DB.
        patcher = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": self.db,
            "PODCAST_JOBINDEX_DIR": self.jobindex,
            "PODCAST_ENGINE_STATE_DIR": str(self.base),
            "PODCAST_LEDGER_DIR": str(self.base / "intake-ledger"),
        }, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ("CC_BASE_URL", "PODCAST_TEST_CONTACT_ID", "PODCAST_INTAKE_ROUTE_ID"):
            os.environ.pop(var, None)
        self._jobs = 0

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPTS / "podcast_state.py"), "--json", *args],
                              capture_output=True, text=True, timeout=60, env=self.env)

    def _bridge_job(self, product, show_name=None, contact_id="guest-01",
                    client_id="client-one", mode="interview_style_podcast"):
        """Make a job the real way: the survey webhook claims the ledger record
        and bridges its canonical payload into SQLite. The bridge passes no
        --show-name, so the job row's show_name is NULL."""
        canonical = {
            "mode": mode,
            "style": "vulnerable",
            "contact_id": contact_id,
            "location_id": "loc-0001",
            "product": product,
            "host_name": "Host One",
            "first_name": "Guest",
        }
        if show_name is not None:
            canonical["show_name"] = show_name
        self._jobs += 1
        job_key = "pd-%s-%016d" % (contact_id.replace(" ", ""), self._jobs)
        claimed, _rec = ledger.claim(job_key, canonical, state="received", base=str(self.base))
        self.assertTrue(claimed, "ledger claim must create the record")
        verdict = {}
        intake_handler._bridge_and_record(
            job_key, canonical, str(self.base),
            {"route_id": "podcast-intake-" + client_id, "base": str(self.base),
             "mode": "no-flow"},
            verdict, None)
        self.assertEqual(verdict.get("bridge"), "ok", verdict)
        return verdict["job_id"]

    def _row(self, job_id):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            return dict(conn.execute("SELECT * FROM podcast_jobs WHERE job_id = ?",
                                     (job_id,)).fetchone())
        finally:
            conn.close()

    def _payload(self, job_id):
        conn = sqlite3.connect(self.db)
        try:
            raw = conn.execute(
                "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
                (job_id,)).fetchone()[0]
        finally:
            conn.close()
        return json.loads(raw)

    def _speaker(self, job_id, contact_id):
        r = self._ps("speaker", "add", "--job-id", job_id,
                     "--contact-id", contact_id, "--role", "guest")
        self.assertEqual(r.returncode, 0, r.stderr)

    def _permission(self, client="client-one", show="Show Alpha", guest="guest-01"):
        r = self._ps("permission", "grant", "--client-id", client,
                     "--show-name", show, "--contact-id", guest,
                     "--wording-version", "wv1", "--scope", "guest voice")
        self.assertEqual(r.returncode, 0, r.stderr)
        pid = json.loads(r.stdout)["permission_id"]
        uploaded = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        r = self._ps("sample", "add", "--permission-id", pid, "--contact-id", guest,
                     "--store", "drive", "--file-ref", "ref-" + guest,
                     "--state", "stored", "--uploaded-at", uploaded)
        self.assertEqual(r.returncode, 0, r.stderr)
        return pid

    def _reserve(self, pid, jid):
        return self._ps("permission", "reserve", "--permission-id", pid, "--job-id", jid)

    # -- the real job shape: survey-bridged jobs for all three products -------

    def test_basic_bridged_job_reserves_its_guest_voice(self):
        jid = self._bridge_job("basic", "Show Alpha")
        self.assertIsNone(self._row(jid)["show_name"],
                          "the survey bridge never copies show_name to the job row")
        self.assertEqual(self._payload(jid)["show_name"], "Show Alpha")
        r = self._reserve(self._permission(show="Show Alpha"), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    def test_duo_bridged_job_reserves_its_guest_voice(self):
        jid = self._bridge_job("duo", "Show Alpha")
        self._speaker(jid, "guest-01")
        self.assertIsNone(self._row(jid)["show_name"])
        r = self._reserve(self._permission(guest="guest-01"), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    def test_roundtable_bridged_job_reserves_a_guest_voice(self):
        jid = self._bridge_job("roundtable", "Show Alpha", contact_id="host-01")
        self._speaker(jid, "guest-02")
        self._speaker(jid, "guest-03")
        self.assertIsNone(self._row(jid)["show_name"])
        r = self._reserve(self._permission(guest="guest-02"), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    def test_show_spacing_and_letter_case_are_the_same_show(self):
        jid = self._bridge_job("duo", "Show Alpha")
        self._speaker(jid, "guest-01")
        r = self._reserve(self._permission(show="  show   ALPHA "), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    # -- scope refusals keep refusing ----------------------------------------

    def test_other_client_is_refused(self):
        jid = self._bridge_job("basic", "Show Alpha")
        r = self._reserve(self._permission(client="client-two"), jid)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different client", r.stderr)

    def test_other_show_is_refused(self):
        jid = self._bridge_job("basic", "Show Alpha")
        r = self._reserve(self._permission(show="Show Beta"), jid)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different show", r.stderr)

    def test_other_guest_is_refused(self):
        jid = self._bridge_job("duo", "Show Alpha")
        self._speaker(jid, "guest-01")
        r = self._reserve(self._permission(guest="guest-02"), jid)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different guest", r.stderr)

    def test_guest_speaker_row_on_the_job_is_same_guest(self):
        jid = self._bridge_job("duo", "Show Alpha")
        self._speaker(jid, "guest-02")
        r = self._reserve(self._permission(guest="guest-02"), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    # -- the other show places and the empty case -----------------------------

    def test_direct_job_row_show_still_reserves(self):
        payload = os.path.join(self.tmp, "payload.json")
        with open(payload, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"preset": "interview"}))
        created = self._ps("create", "--client-id", "client-one",
                           "--location-id", "loc-one", "--contact-id", "guest-01",
                           "--mode", "interview_style_podcast", "--style", "vulnerable",
                           "--show-name", "Show Alpha", "--payload-file", payload)
        self.assertEqual(created.returncode, 0, created.stderr)
        jid = json.loads(created.stdout)["job_id"]
        r = self._reserve(self._permission(show="Show Alpha"), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    def test_guest_invitation_show_is_used_when_payload_and_row_have_none(self):
        jid = self._bridge_job("duo", show_name=None)
        self._speaker(jid, "guest-01")
        self.assertIsNone(self._row(jid)["show_name"])
        self.assertNotIn("show_name", self._payload(jid))
        inv = self._ps("invitation", "create", "--job-id", jid,
                       "--contact-id", "guest-01", "--purpose", "interview")
        self.assertEqual(inv.returncode, 0, inv.stderr)
        inv_id = json.loads(inv.stdout)["invitation_id"]
        upd = self._ps("invitation", "set", "--invitation-id", inv_id,
                       "--show-name", "Show Alpha")
        self.assertEqual(upd.returncode, 0, upd.stderr)
        r = self._reserve(self._permission(show="Show Alpha"), jid)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    def test_job_with_no_show_anywhere_is_refused_naming_the_missing_show(self):
        jid = self._bridge_job("basic", show_name=None, mode="personal_podcast_style")
        self.assertIsNone(self._row(jid)["show_name"])
        self.assertNotIn("show_name", self._payload(jid))
        r = self._reserve(self._permission(show="Show Alpha"), jid)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("no show name", r.stderr)
        self.assertIn("stored payload, job row or guest invitation", r.stderr)
        self.assertIn("reserve refused", r.stderr)


if __name__ == "__main__":
    unittest.main()
