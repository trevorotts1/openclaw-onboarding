#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: Duo guest invitation at survey intake (audit fix 30)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DB, ledger and
# job-index dirs with the real shipped schema, and fake Convert and Flow
# replies. Proves a Duo interview survey makes its one interview invitation
# with guest_invite.py create right after the job and its stored payload exist,
# so the Command Center connect screen lookup finds it (contact, purpose
# interview, state created or sent, created in the last 15 minutes, link not
# expired) and the client's Duo invite hook (workflow 07) gets the link.
# Basic, Personal and Roundtable jobs and a client with Duo switched off make
# none; a repeated webhook, an operator retry or a later delivery reuse the
# live invitation and never send a second message, including two identical
# deliveries at once; a failed send keeps the
# survey and the job, records the problem for the operator, and the later
# retry finishes it.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_duo_invitation.py
# =============================================================================
"""A Duo survey intake makes the one guest invitation the connect screen finds."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"
if str(_WEBHOOK) not in sys.path:
    sys.path.insert(0, str(_WEBHOOK))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


IH = _load("intake_handler", _WEBHOOK / "intake_handler.py")
GI = _load("guest_invite", _SCRIPTS / "guest_invite.py")
JE = _load("job_events", _SCRIPTS / "job_events.py")

LOC = "LOC0000000000000000abcd"
GUEST = "CNTduosurvey000001"
HOOK = "https://hook.example.invalid/guest-invite"
FIELD_ID = "fld_voice_state"
CC_PUBLIC_URL = "https://center.example.invalid"
PLACEHOLDER = "SET-AT-PROVISIONING"


class _FakeGhl:
    """Made-up Convert and Flow replies for one location."""

    location_id = LOC
    _pit = "fixture-token"

    def __init__(self, hook=HOOK, contact_id=GUEST):
        self.hook = hook
        self.contact_id = contact_id
        self.opted_out = False
        self.paths = []

    def get(self, path, version):
        self.paths.append(path)
        if path.endswith("/customValues"):
            return {"customValues": [
                {"name": "podcast_guest_invite_hook_url", "value": self.hook},
                {"name": "podcast_roundtable_invite_hook_url", "value": ""},
            ]}
        if path.startswith("/contacts/"):
            contact = {"id": path.rsplit("/", 1)[-1], "locationId": LOC,
                       "email": "guest@example.test", "phone": "+13015550100"}
            if self.opted_out:
                contact["dnd"] = True
            return {"contact": contact}
        raise AssertionError("unexpected Convert and Flow read: %s" % path)


class DuoInvitationIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="intake-duo-invite-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base = os.path.join(self.tmp, "engine-state")
        self.db = os.path.join(self.tmp, "podcast-engine.db")
        self.env = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": self.db,
            "PODCAST_LEDGER_DIR": os.path.join(self.tmp, "intake-ledger"),
            "PODCAST_JOBINDEX_DIR": os.path.join(self.tmp, "job-index"),
            "PODCAST_ENGINE_STATE_DIR": self.base,
            "CC_PUBLIC_URL": CC_PUBLIC_URL,
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        modules = mock.patch.dict(sys.modules, {"guest_invite": GI, "job_events": JE})
        modules.start()
        self.addCleanup(modules.stop)

        self.ghl = _FakeGhl()
        self.posts = []
        self.delivered = []
        self.fail_next_post = False
        self.ghl_calls = []

        def fake_post(hook_url, body, custom_value):
            self.posts.append((hook_url, body, custom_value))
            if self.fail_next_post:
                self.fail_next_post = False
                raise GI.InviteError(
                    "Convert and Flow invite webhook post failed: URLError")
            self.delivered.append((hook_url, body, custom_value))

        def fake_ghl_call(method, path, pit, body=None):
            self.ghl_calls.append((method, path))
            if method == "GET" and path.endswith("/customFields"):
                return 200, {"customFields": [
                    {"id": FIELD_ID, "fieldKey": "contact.podcast_guest_voice_state"}]}
            if method == "PUT":
                return 200, {}
            if method == "GET" and path.startswith("/contacts/"):
                return 200, {"contact": {
                    "id": GUEST, "locationId": LOC,
                    "customFields": [{"id": FIELD_ID, "value": ""}]}}
            return 404, {}

        for target, value in (
                ("_make_client", lambda location_id: self.ghl),
                ("_post_invitation", fake_post)):
            patcher = mock.patch.object(GI, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        ghl = mock.patch.object(JE, "_ghl_call", side_effect=fake_ghl_call)
        ghl.start()
        self.addCleanup(ghl.stop)

        # guest_invite.py is spawned as its own child process. The child is run
        # in process under the fake Convert and Flow replies, so the real
        # guest_invite.py and podcast_state.py still run and no real call is made.
        self._real_run = subprocess.run
        self.child_envs = []

        def fake_run(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and len(cmd) > 1 \
                    and os.path.basename(str(cmd[1])) == "guest_invite.py":
                self.child_envs.append(kwargs.get("env") or {})
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = GI.main([str(part) for part in cmd[2:]])
                return subprocess.CompletedProcess(cmd, rc, out.getvalue(), "")
            return self._real_run(cmd, *args, **kwargs)

        runner = mock.patch.object(subprocess, "run", side_effect=fake_run)
        runner.start()
        self.addCleanup(runner.stop)
        self.tables = IH.mapper.load_tables()

    # -- made-up survey bodies and read-only helpers -------------------------

    def _body(self, product="Join the host in my own voice",
              mode="Interview Style Podcast", contact=GUEST, **over):
        data = {
            "mode": mode,
            "style": "Counter Intuitive (challenge the obvious)",
            "contactId": contact, "locationId": LOC,
            "podcastId": "pb-77", "firstName": "Dana",
            "show_name": "Quiet Edge", "host_name": "Dana Host",
            "podcast_survey__barry_q1": "Silence is the strategy.",
            "podcast_survey__barry_q6": "The moment I stopped hiding.",
            "podcast_interview_smiq": "I disclose the AI assist up front.",
        }
        if product is not None:
            data["product"] = product
        data.update(over)
        return {"data": data}

    def _handle(self, body):
        config = {"expected_location_id": LOC, "test_contact_id": "",
                  "route_id": "podcast-intake-fixture", "base": self.base,
                  "mode": "no-flow"}
        return IH.handle(body, config, self.tables)

    def _rows(self, sql, params=()):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def _alerts(self):
        path = os.path.join(self.base, "operator-alerts", "alerts.ndjson")
        if not os.path.isfile(path):
            return []
        with open(path, "r", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def _connect_lookup(self, contact_id):
        """The Command Center connect screen lookup, read only, as SQL against
        this job database (src/lib/guest/session.ts findConnectInvitation:
        purpose interview, state created or sent, created in the last 15
        minutes, link not expired)."""
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT invitation_id, job_id, contact_id, show_name, product, "
                "purpose, token_expires_at, state, created_at FROM podcast_invitations "
                "WHERE contact_id = ? AND purpose = 'interview' "
                "AND state IN ('created', 'sent') "
                "AND created_at >= datetime('now', '-15 minutes') "
                "ORDER BY created_at DESC LIMIT 1", (contact_id,)).fetchone()
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        if row is None:
            return None
        expires = datetime.strptime(row["token_expires_at"], "%Y-%m-%d %H:%M:%S") \
            .replace(tzinfo=timezone.utc)
        if expires <= datetime.now(timezone.utc):
            return None
        return dict(row)

    def _ps(self, *args):
        return subprocess.run(
            [sys.executable, str(_SCRIPTS / "podcast_state.py"),
             "--db-path", self.db, "--json", *args],
            capture_output=True, text=True, timeout=60)

    # -- Duo on: one interview invitation the connect screen finds -----------

    def test_duo_on_survey_makes_one_interview_invitation_the_connect_lookup_finds(self):
        body = self._body()
        # The guest reaches the connect screen before the webhook arrives:
        # nothing is there yet.
        self.assertIsNone(self._connect_lookup(GUEST))

        verdict = self._handle(body)
        self.assertEqual(verdict.get("status"), "accepted", verdict)
        self.assertEqual(verdict["duo_invitation"]["action"], "sent", verdict)
        job_id = verdict["job_id"]
        job = self._rows("SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,))[0]
        self.assertEqual(job["product"], "duo")
        self.assertEqual(job["mode"], "interview_style_podcast")
        self.assertEqual(job["contact_id"], GUEST)

        invs = self._rows("SELECT * FROM podcast_invitations WHERE job_id = ?", (job_id,))
        self.assertEqual(len(invs), 1)
        inv = invs[0]
        self.assertEqual(inv["contact_id"], GUEST)
        self.assertEqual(inv["purpose"], "interview")
        self.assertEqual(inv["product"], "duo")
        self.assertEqual(inv["show_name"], "Quiet Edge")
        self.assertEqual(inv["state"], "sent")
        self.assertEqual(len(inv["token_hash"]), 64)
        created = datetime.strptime(inv["created_at"], "%Y-%m-%d %H:%M:%S") \
            .replace(tzinfo=timezone.utc)
        self.assertLess(abs((datetime.now(timezone.utc) - created).total_seconds()), 300)
        expires = datetime.strptime(inv["token_expires_at"], "%Y-%m-%d %H:%M:%S") \
            .replace(tzinfo=timezone.utc)
        self.assertGreater(expires, datetime.now(timezone.utc) + timedelta(days=6))

        # The webhook arrived and the connect screen poll finds the invitation.
        found = self._connect_lookup(GUEST)
        self.assertIsNotNone(found)
        self.assertEqual(found["invitation_id"], inv["invitation_id"])
        self.assertEqual(found["job_id"], job_id)
        self.assertEqual(found["show_name"], "Quiet Edge")

        # One link went to the client's own Duo invite hook (workflow 07).
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(len(self.delivered), 1)
        hook_url, post_body, custom_value = self.delivered[0]
        self.assertEqual(hook_url, HOOK)
        self.assertEqual(custom_value, "podcast_guest_invite_hook_url")
        self.assertEqual(post_body["contact_id"], GUEST)
        self.assertEqual(post_body["invitation_id"], inv["invitation_id"])
        self.assertEqual(post_body["show_name"], "Quiet Edge")
        self.assertEqual(post_body["host_name"], "Dana Host")
        self.assertTrue(post_body["link"].startswith(CC_PUBLIC_URL + "/guest/"))
        self.assertEqual(post_body["deadline"], inv["token_expires_at"])
        self.assertEqual(self.child_envs[0].get("PODCAST_DB_PATH"), self.db)

    # -- Duo off: the intake behaves as before and makes none ----------------

    def test_duo_off_for_the_client_makes_no_invitation(self):
        cases = (
            ("placeholder", PLACEHOLDER, "CNTduooff0000001"),
            ("missing", "", "CNTduooff0000002"),
        )
        for label, hook_value, contact in cases:
            with self.subTest(switch=label):
                self.ghl.hook = hook_value
                verdict = self._handle(self._body(contact=contact))
                self.assertEqual(verdict.get("status"), "accepted", verdict)
                self.assertEqual(verdict["duo_invitation"]["action"], "off", verdict)
                self.assertEqual(verdict["duo_invitation"]["detail"][:9], "Duo is of")
                job_id = verdict["job_id"]
                job = self._rows("SELECT * FROM podcast_jobs WHERE job_id = ?",
                                 (job_id,))
                self.assertEqual(len(job), 1, "the job stays saved")
                self.assertEqual(job[0]["product"], "duo")
                self.assertEqual(self._rows(
                    "SELECT * FROM podcast_invitations WHERE job_id = ?", (job_id,)), [])
                self.assertEqual(self.posts, [], "no guest message while Duo is off")
                self.assertEqual(self.delivered, [])
                self.assertIsNone(self._connect_lookup(contact))
                self.assertEqual(self._alerts(), [], "off is not a failure")

    # -- Basic, Personal and Roundtable jobs make none here ------------------

    def test_basic_personal_and_roundtable_make_no_invitation_here(self):
        cases = (
            ("basic", self._body(product="The host tells my story",
                                 contact="CNTother0000001"), "basic"),
            ("basic absent", self._body(product=None, contact="CNTother0000002"),
             "basic"),
            ("personal", self._body(product="The host tells my story",
                                    mode="Personal Podcast Style",
                                    contact="CNTother0000003"),
             "basic"),
            ("personal duo", self._body(product="Join the host in my own voice",
                                        mode="Personal Podcast Style",
                                        contact="CNTother0000004"), "duo"),
            ("roundtable", self._body(product="Podcast Roundtable",
                                      contact="CNTother0000005"), "roundtable"),
        )
        for label, body, product in cases:
            with self.subTest(case=label):
                verdict = self._handle(body)
                self.assertEqual(verdict.get("status"), "accepted", verdict)
                self.assertNotIn("duo_invitation", verdict)
                job_id = verdict["job_id"]
                job = self._rows("SELECT * FROM podcast_jobs WHERE job_id = ?",
                                 (job_id,))
                self.assertEqual(len(job), 1)
                self.assertEqual(job[0]["product"], product)
                self.assertEqual(self._rows(
                    "SELECT * FROM podcast_invitations WHERE job_id = ?", (job_id,)), [])
                self.assertEqual(self.posts, [])
                self.assertEqual(self.ghl.paths, [], "no Convert and Flow read")
                self.assertEqual(self.ghl_calls, [])
                self.assertEqual(self._alerts(), [])

    # -- repeated webhook, retry and a later step reuse the live invitation --

    def test_repeated_webhook_and_retry_reuse_the_live_invitation(self):
        body = self._body()
        first = self._handle(body)
        self.assertEqual(first["duo_invitation"]["action"], "sent")
        job_id = first["job_id"]
        reads_after_first = len(self.ghl.paths)
        ghl_after_first = len(self.ghl_calls)

        again = self._handle(body)
        self.assertEqual(again.get("status"), "duplicate", again)
        self.assertEqual(again["duo_invitation"]["action"], "already_invited")
        self.assertEqual(len(self._rows("SELECT * FROM podcast_invitations")), 1)
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(len(self.ghl.paths), reads_after_first,
                         "a repeated webhook makes no Convert and Flow read")
        self.assertEqual(len(self.ghl_calls), ghl_after_first)

        # A later step asking again reuses the same live invitation.
        self.assertEqual(IH._duo_invitation(job_id)["action"],
                         "already_invited")
        self.assertEqual(len(self.delivered), 1)

        # An operator-sanctioned retry of the failed job reuses it too.
        failed = self._ps("fail", "--job-id", job_id, "--step", "fixture",
                          "--error", "fixture failure")
        self.assertEqual(failed.returncode, 0, failed.stderr)
        retry = self._handle(self._body(retry=True))
        self.assertEqual(retry.get("status"), "accepted", retry)
        self.assertTrue(retry.get("retry"))
        self.assertEqual(retry["duo_invitation"]["action"], "already_invited")
        self.assertEqual(len(self._rows("SELECT * FROM podcast_invitations")), 1)
        self.assertEqual(len(self.delivered), 1, "no second message")
        self.assertEqual(len(self.ghl.paths), reads_after_first)

    # -- two identical deliveries at once make one invitation, one message ---

    def test_concurrent_identical_deliveries_make_one_sent_invitation_and_one_message(self):
        body = self._body(contact="CNTrace000000001")
        in_post = threading.Event()
        release = threading.Event()
        real_post = GI._post_invitation

        def held_post(hook_url, post_body, custom_value):
            in_post.set()
            release.wait(timeout=30)
            return real_post(hook_url, post_body, custom_value)

        results = {}

        def deliver(name):
            try:
                results[name] = self._handle(body)
            except Exception as exc:  # noqa: BLE001 - reported by assertions
                results[name] = {"exception": "%s: %s" % (type(exc).__name__, exc)}

        with mock.patch.object(GI, "_post_invitation", held_post):
            first = threading.Thread(target=deliver, args=("first",))
            first.start()
            self.assertTrue(in_post.wait(timeout=30),
                            "the first delivery never reached the invite post")
            second = threading.Thread(target=deliver, args=("second",))
            second.start()
            second.join(timeout=60)
            self.assertFalse(second.is_alive(),
                             "the second delivery waited on the first")
            release.set()
            first.join(timeout=60)
        self.assertFalse(first.is_alive(), "the first delivery never finished")
        self.assertEqual(results["first"].get("status"), "accepted", results["first"])
        self.assertEqual(results["first"]["duo_invitation"]["action"], "sent",
                         results["first"])
        self.assertEqual(results["second"].get("status"), "duplicate",
                         results["second"])
        self.assertEqual(results["second"]["duo_invitation"]["action"],
                         "already_invited", results["second"])
        job_id = results["first"]["job_id"]
        rows = self._rows(
            "SELECT * FROM podcast_invitations WHERE job_id = ? ORDER BY invitation_id",
            (job_id,))
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["state"], "sent")
        self.assertEqual(len(self.posts), 1, "only the holder attempted the send")
        self.assertEqual(len(self.delivered), 1, "one guest message")
        self.assertEqual(self.delivered[0][1]["invitation_id"],
                         rows[0]["invitation_id"])
        self.assertEqual(self._alerts(), [])

    # -- a failed send keeps the job, records it, and the retry finishes it --

    def test_failed_send_keeps_the_job_records_the_problem_and_a_later_retry_finishes_it(self):
        self.fail_next_post = True
        body = self._body()
        verdict = self._handle(body)
        self.assertEqual(verdict.get("status"), "accepted", verdict)
        self.assertEqual(verdict["duo_invitation"]["action"], "failed")
        self.assertEqual(verdict["operator_alert"]["condition"],
                         "duo_invitation_failed")
        job_id = verdict["job_id"]
        job = self._rows("SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,))
        self.assertEqual(len(job), 1, "the job stays saved")
        self.assertEqual(job[0]["status"], "received")
        invs = self._rows("SELECT * FROM podcast_invitations WHERE job_id = ?",
                          (job_id,))
        self.assertEqual(len(invs), 1)
        self.assertEqual(invs[0]["state"], "created")
        self.assertEqual(len(self.posts), 1, "the send was attempted once")
        self.assertEqual(self.delivered, [])
        alerts = self._alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["condition"], "duo_invitation_failed")
        self.assertEqual(alerts[0]["job"], job_id)
        self.assertIn("invite webhook", alerts[0]["detail"])
        # The undelivered row is fresh, so the connect screen still finds it.
        self.assertIsNotNone(self._connect_lookup(GUEST))

        # The same event delivered again finishes the send: one link, one
        # fresh row, the old undelivered row replaced.
        retry = self._handle(body)
        self.assertEqual(retry["duo_invitation"]["action"], "resent", retry)
        self.assertEqual(len(self.delivered), 1)
        rows = self._rows(
            "SELECT * FROM podcast_invitations WHERE job_id = ? "
            "ORDER BY invitation_id", (job_id,))
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(r["state"] for r in rows), ["replaced", "sent"])
        sent = [r for r in rows if r["state"] == "sent"][0]
        self.assertEqual(sent["contact_id"], GUEST)
        self.assertEqual(sent["show_name"], "Quiet Edge")
        self.assertEqual(sent["purpose"], "interview")
        self.assertEqual(self.delivered[0][1]["invitation_id"],
                         sent["invitation_id"])
        self.assertEqual(len(self._alerts()), 1, "the retry adds no second alert")
        found = self._connect_lookup(GUEST)
        self.assertIsNotNone(found)
        self.assertEqual(found["invitation_id"], sent["invitation_id"])

        # A further delivery reuses the live invitation: no second message.
        third = self._handle(body)
        self.assertEqual(third["duo_invitation"]["action"], "already_invited")
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(len(self._rows(
            "SELECT * FROM podcast_invitations WHERE job_id = ?", (job_id,))), 2)

    def test_switch_read_error_is_recorded_and_the_next_delivery_finishes_it(self):
        body = self._body(contact="CNTswitch0000001")
        with mock.patch.object(
                GI, "_make_client",
                side_effect=GI.InviteError(
                    "Convert and Flow Location token not resolved")):
            first = self._handle(body)
        self.assertEqual(first.get("status"), "accepted", first)
        self.assertEqual(first["duo_invitation"]["action"], "failed")
        self.assertEqual(first["operator_alert"]["condition"],
                         "duo_invitation_failed")
        job_id = first["job_id"]
        self.assertEqual(self._rows(
            "SELECT * FROM podcast_invitations WHERE job_id = ?", (job_id,)), [])
        alerts = self._alerts()
        self.assertEqual(len(alerts), 1)
        self.assertIn("Location token not resolved", alerts[0]["detail"])
        self.assertEqual(self.delivered, [])

        # The same event delivered again finishes it: one invitation, one link.
        again = self._handle(body)
        self.assertEqual(again["duo_invitation"]["action"], "sent", again)
        self.assertEqual(len(self.delivered), 1)
        invs = self._rows("SELECT * FROM podcast_invitations WHERE job_id = ?",
                          (job_id,))
        self.assertEqual(len(invs), 1)
        self.assertEqual(invs[0]["state"], "sent")
        self.assertEqual(len(self._alerts()), 1, "the retry adds no second alert")

    def test_opted_out_guest_gets_no_message_and_the_refusal_stays_in_guest_invite(self):
        self.ghl.opted_out = True
        verdict = self._handle(self._body(contact="CNToptout0000001"))
        self.assertEqual(verdict.get("status"), "accepted", verdict)
        self.assertEqual(verdict["duo_invitation"]["action"], "refused", verdict)
        self.assertIn("opted out", verdict["duo_invitation"]["detail"])
        self.assertEqual(self.delivered, [], "nothing is sent to an opted-out guest")
        self.assertEqual(self._alerts(), [], "a pre-send refusal is not a failure")
        job_id = verdict["job_id"]
        invs = self._rows("SELECT * FROM podcast_invitations WHERE job_id = ?",
                          (job_id,))
        self.assertEqual(len(invs), 1)
        self.assertEqual(invs[0]["state"], "created")


if __name__ == "__main__":
    unittest.main(verbosity=2)
