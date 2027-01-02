#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: delete request removes one recording
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database with the real shipped schema. Proves a delete request that names a
# sample_id removes only that recording and its permission, a request asking
# for everything (no sample_id, all, or scope all) removes every recording
# for the contact, and job_events passes the sample scope through.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_voice_delete_scope.py
# =============================================================================
"""A delete request removes only the recording it was made for unless asked for everything."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load("podcast_state", _SCRIPTS / "podcast_state.py")
JE = _load("job_events", _SCRIPTS / "job_events.py")
_TARGET = _SCRIPTS / "delete_guest_samples.py"


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="voice-delete-scope-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.state_dir = self.root / "engine-state"
        self.env = dict(
            os.environ,
            PODCAST_DB_PATH=str(self.db),
            PODCAST_ENGINE_STATE_DIR=str(self.state_dir),
        )
        self._saved = {k: os.environ.get(k)
                       for k in ("PODCAST_DB_PATH", "PODCAST_ENGINE_STATE_DIR")}
        os.environ["PODCAST_DB_PATH"] = str(self.db)
        os.environ["PODCAST_ENGINE_STATE_DIR"] = str(self.state_dir)
        self.assertEqual(self._state("init").returncode, 0)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _state(self, *args):
        return subprocess.run(
            [sys.executable, str(_SCRIPTS / "podcast_state.py"),
             "--db-path", str(self.db), "--json"] + [str(a) for a in args],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _data(self, result):
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def _rows(self, sql, params=()):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


class JobEventsDeleteScopeTests(_Fixture):
    def _event(self, event_id, **data):
        events = self.root / "events"
        events.mkdir(exist_ok=True)
        body = {"source": "podcast-event", "event_id": event_id,
                "event": "voice_delete_requested", "at": "2027-01-02T01:00:00Z",
                "job_id": "job-1", "contact_id": "ct-1", "data": data}
        path = events / (event_id + ".json")
        path.write_text(json.dumps(body), encoding="utf-8")
        return str(events), path

    def _run(self, event_id, **data):
        calls = []

        def fake_run(script, args):
            calls.append((script, list(args)))
            return 0, "", ""

        events, _path = self._event(event_id, **data)
        with mock.patch.object(JE, "_run_capture", side_effect=fake_run):
            result, code = JE.handle_file(events, str(_path), str(self.db))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        return calls

    def test_sample_id_scopes_the_request_to_that_recording(self):
        calls = self._run("ev_del_1", sample_id="smp-one")
        self.assertEqual(calls, [(
            "delete_guest_samples.py",
            ["--request", "--contact-id", "ct-1", "--sample-id", "smp-one"])])

    def test_no_sample_id_removes_everything_for_the_contact(self):
        calls = self._run("ev_del_2")
        self.assertEqual(calls, [(
            "delete_guest_samples.py", ["--request", "--contact-id", "ct-1"])])

    def test_asked_for_everything_ignores_a_sample_id(self):
        calls = self._run("ev_del_3", sample_id="smp-one", all=True)
        self.assertEqual(calls[0][1], ["--request", "--contact-id", "ct-1"])
        calls = self._run("ev_del_4", sample_id="smp-one", scope="all")
        self.assertEqual(calls[0][1], ["--request", "--contact-id", "ct-1"])


class DeleteRequestScopeTests(_Fixture):
    def _seed_two_recordings(self):
        payload = self.root / "payload.json"
        payload.write_text(json.dumps({"preset": "interview", "_test": True,
                                       "show_name": "Fixture Show"}),
                           encoding="utf-8")
        job_id = self._data(self._state(
            "create", "--client-id", "fixture-client",
            "--location-id", "fixture-location", "--contact-id", "guest-one",
            "--mode", "interview_style_podcast", "--style", "provocative",
            "--payload-file", str(payload), "--show-name", "Fixture Show",
            "--product", "duo"))["job_id"]
        perm_a = self._data(self._state(
            "permission", "grant", "--job-id", job_id,
            "--client-id", "fixture-client", "--show-name", "Show A",
            "--contact-id", "guest-one", "--wording-version", "v1",
            "--scope", "interview"))["permission_id"]
        perm_b = self._data(self._state(
            "permission", "grant", "--job-id", job_id,
            "--client-id", "fixture-client", "--show-name", "Show B",
            "--contact-id", "guest-one", "--wording-version", "v1",
            "--scope", "interview"))["permission_id"]
        sample_a = self._data(self._state(
            "sample", "add", "--permission-id", perm_a, "--contact-id", "guest-one",
            "--state", "stored"))["sample_id"]
        sample_b = self._data(self._state(
            "sample", "add", "--permission-id", perm_b, "--contact-id", "guest-one",
            "--state", "stored"))["sample_id"]
        return perm_a, perm_b, sample_a, sample_b

    def _request(self, *extra):
        result = subprocess.run(
            [sys.executable, str(_TARGET), "--request", "--contact-id", "guest-one",
             "--db-path", str(self.db),
             "--state-dir", self.env["PODCAST_ENGINE_STATE_DIR"]] + list(extra),
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_one_sample_request_removes_only_that_recording(self):
        perm_a, perm_b, sample_a, sample_b = self._seed_two_recordings()
        out = self._request("--sample-id", sample_a)
        self.assertEqual([s["sample_id"] for s in out["receipt"]["samples"]], [sample_a])
        self.assertTrue(out["receipt"]["due_at"])
        self.assertEqual([p["permission_id"] for p in out["receipt"]["permissions_revoked"]],
                         [perm_a])
        perms = {r["permission_id"]: r["state"]
                 for r in self._rows("SELECT permission_id, state FROM podcast_voice_permissions")}
        self.assertEqual(perms[perm_a], "revoked")
        self.assertEqual(perms[perm_b], "active",
                         "the other show's permission is untouched")
        samples = {r["sample_id"]: r["state"]
                   for r in self._rows("SELECT sample_id, state FROM podcast_voice_samples")}
        self.assertNotEqual(samples[sample_b], "delete_requested",
                            "the other recording is untouched")
        still_b = self._rows("SELECT delete_due_at FROM podcast_voice_samples "
                             "WHERE sample_id = ?", (sample_b,))[0]
        self.assertIsNone(still_b["delete_due_at"])

    def test_request_without_sample_id_removes_everything_for_the_contact(self):
        perm_a, perm_b, sample_a, sample_b = self._seed_two_recordings()
        out = self._request()
        self.assertEqual(sorted(s["sample_id"] for s in out["receipt"]["samples"]),
                         sorted([sample_a, sample_b]))
        perms = {r["permission_id"]: r["state"]
                 for r in self._rows("SELECT permission_id, state FROM podcast_voice_permissions")}
        self.assertEqual(perms[perm_a], "revoked")
        self.assertEqual(perms[perm_b], "revoked")

    def test_unknown_sample_id_revokes_nothing(self):
        perm_a, perm_b, sample_a, sample_b = self._seed_two_recordings()
        out = self._request("--sample-id", "smp-not-this-guest")
        self.assertEqual(out["receipt"]["samples"], [])
        self.assertEqual(out["receipt"]["permissions_revoked"], [])
        perms = {r["permission_id"]: r["state"]
                 for r in self._rows("SELECT permission_id, state FROM podcast_voice_permissions")}
        self.assertEqual(perms[perm_a], "active")
        self.assertEqual(perms[perm_b], "active")


if __name__ == "__main__":
    unittest.main(verbosity=2)
