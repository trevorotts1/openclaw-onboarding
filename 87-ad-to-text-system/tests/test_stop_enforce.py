"""STOP-FIX section 4, offline: the CRM write, retry, alert and pause. However a stop was recognised.

A stand-in CRM, never the network. Every value is invented.
"""
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import provider_feed as feed
import receiver
from crm import dnd, inbound
from crm.highlevel import HighLevel, ProviderRejected
from crm.journal import InstallationBlocked

DAY = 86400


class CRM:
    """Contacts with HighLevel's documented partial update. `fail` breaks the write."""
    location = "lab"

    def __init__(self):
        self.contacts, self.calls, self.fail = {}, [], None

    def contact(self, cid, **over):
        return self.contacts.setdefault(cid, {"id": cid, "locationId": "lab", "dnd": False,
                                              "dndSettings": {}, **over})

    def request(self, method, path, *, version="v3", body=None, **_):
        self.calls.append((method, path, body))
        cid = path.rsplit("/", 1)[1]
        if method == "PUT":
            if self.fail == "ignored":
                return {"succeeded": True}
            if self.fail:
                raise self.fail
            self.contact(cid)["dndSettings"].update(body["dndSettings"])
            return {"succeeded": True}
        return {"contact": json.loads(json.dumps(self.contact(cid)))}

    def writes(self):
        return [c for c in self.calls if c[0] == "PUT"]


class StopBase(unittest.TestCase):
    external = "openclaw"

    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(volume.cleanup)
        root = Path(volume.name).resolve()
        self.scope = {"locationId": "lab", "provider": "ghl", "campaignId": "offer", "pilot": True}
        env = patch.dict(os.environ, {
            "AD_TO_TEXT_PILOT_ONLY": "1", "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead", "other"]),
            "AD_TO_TEXT_LOCATION_ID": "lab", "AD_TO_TEXT_CRM_STATE_DIR": str(root),
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "original", "AD_TO_TEXT_PROVIDER": "ghl",
            "AD_TO_TEXT_COMPANY_ID": "lab-co", "AD_TO_TEXT_WORKSPACE_ID": "sample",
            "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install", "AD_TO_TEXT_TENANT_ID": "lab",
            "CC_PUBLIC_URL": "https://invalid.example", "AD_TO_TEXT_SOURCE_RETENTION_DAYS": "7",
            "AD_TO_TEXT_SYNC_SCOPES": str(root / "scopes.json"),
            "AD_TO_TEXT_EVENT_SECRET": "0" * 64, "AD_TO_TEXT_SOURCE_SECRET": "1" * 64,
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        identity = feed.installation()
        identity.pop("permissionRevision")
        (root / "identity.json").write_text(json.dumps(identity))
        (root / "scopes.json").write_text(json.dumps([self.scope]))
        receiver.initialize()
        self.crm = CRM()
        self.route = {"locationId": "lab", "campaignId": "offer", "revision": 1, "number": "+12025550100",
                      "prefix": "ABCD", "pilot": True}
        for target, value in (("receiver._external", lambda: self.external),
                              ("receiver.live_routes", lambda: [self.route]),
                              ("crm.highlevel.HighLevel", lambda location: self.crm)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.n = 0

    def text(self, body, contact="lead", at=None):
        """Deliver one signed inbound text; returns the dispatch request for it."""
        self.n += 1
        request = {"locationId": "lab", "messageId": f"m{self.n}", "contactId": contact,
                   "conversationId": "thread-" + contact, "to": "+12025550100", "revision": 1,
                   "campaignId": "offer", "pilot": True}
        event = {**request, "body": body, "direction": "inbound", "type": "InboundMessage",
                 "messageType": "SMS", "dateAdded": "mock"}
        with patch.object(receiver, "verified_event", return_value=(event, "synthetic")), \
                patch.object(receiver, "_timestamp", return_value=int((at or time.time()) * 1000)):
            receiver.enqueue(b"synthetic", "signature", "lab")
        return request

    def stop(self, contact="lead"):
        """A recorded stop, however it was recognised."""
        with receiver.closing(receiver.database()) as db, db:
            inbound.queue_stop(db, "lab", contact)

    def dispatch(self, request):
        """True when the text is handed to the outside responder."""
        result = {"decision": "handoff", "continuing": False}
        with patch.object(receiver, "process", return_value=result), \
                patch("skill38_dispatch.enqueue") as queued:
            receiver.dispatch(request)
        return queued.called

    def rows(self, sql):
        with receiver.closing(receiver.database()) as db:
            return db.execute(sql).fetchall()

    def state(self, contact="lead"):
        return [r[0] for r in self.rows(f"SELECT state FROM stop_enforce WHERE contact='{contact}'")]

    def held(self, contact="lead"):
        with receiver.closing(receiver.database()) as db:
            return inbound.opted_out(db, "lab", contact)

    def issues(self):
        return [r[0] for r in self.rows("SELECT reason FROM inbound_issue")]

    def sms(self, contact="lead"):
        return self.crm.contact(contact)["dndSettings"].get("sms", {})


class AdCode(StopBase):
    def test_a_stop_beside_the_ads_code_is_held_and_the_approved_ad_text_is_not(self):
        ad = "Hi! I saw your ad about zzqx roofing."
        self.route["adText"] = ad
        first = self.text(f"{ad}\nHere's my priority code: ABCD-A-TEST234567")
        self.assertEqual(self.issues(), [])
        self.assertTrue(self.dispatch(first))
        later = self.text("buzz somebody else ABCD-A-TEST234567", contact="other")
        self.assertEqual(self.issues(), ["stop-unclear"])
        self.assertFalse(self.dispatch(later))


    def test_a_held_text_on_a_route_without_the_message_is_told_to_the_owner(self):
        self.assertNotIn("adText", self.route)
        self.text("Hi! I saw your ad about zzqx roofing.\nHere's my priority code: ABCD-A-TEST234567")
        self.assertEqual(self.issues(), ["stop-unclear"])


class Switch(StopBase):
    def test_control_an_ordinary_text_is_handed_off(self):
        self.assertTrue(self.dispatch(self.text("ABCD-A-TEST234567 tell me more")))

    def test_r2_the_switch_goes_on_and_other_channels_stay(self):
        self.crm.contact("lead", dndSettings={"email": {"status": "inactive"}})
        self.stop()
        receiver.stop_once()
        self.assertEqual(self.state(), ["done"])
        self.assertEqual((self.sms()["status"], self.sms()["code"]), ("active", dnd.MARK))
        self.assertEqual(self.crm.contact("lead")["dndSettings"]["email"], {"status": "inactive"})
        self.assertEqual([c[2] for c in self.crm.writes()], [{"dndSettings": {"sms": self.sms()}}])

    def test_r3_r4_r5_the_switch_outlives_restart_and_a_month(self):
        self.stop()
        receiver.stop_once()
        receiver.initialize()
        receiver.stop_once(int(time.time()) + 31 * DAY)
        self.assertEqual(self.sms()["status"], "active")
        self.assertEqual(len(self.crm.writes()), 1)

    def test_an_attempt_is_counted_before_the_crm_is_asked(self):
        self.stop()
        seen, ask = [], self.crm.request
        self.crm.request = lambda *a, **k: (seen.append(self.rows("SELECT tries FROM stop_enforce")[0][0]),
                                            ask(*a, **k))[1]
        receiver.stop_once()
        self.assertEqual(seen[0], 1)

    def test_only_the_text_channel_confirms(self):
        self.crm.contact("lead", dnd=True)  # the global flag is not the text channel
        self.crm.contact("other", dndSettings={"SMS": {"status": "permanent"}})
        self.crm.fail = "ignored"
        self.stop()
        self.stop("other")
        receiver.stop_once()
        self.assertEqual((self.state(), self.state("other")), (["pending"], ["done"]))

    def _failure(self, fail, error):
        self.crm.fail = fail
        self.stop()
        now = int(time.time())
        receiver.stop_once(now)
        first = self.rows("SELECT state,tries,due,error FROM stop_enforce")[0]
        self.assertEqual((first[0], first[1], first[3]), ("pending", 1, error))
        receiver.stop_once(first[2])
        second = self.rows("SELECT state,tries,due FROM stop_enforce")[0]
        self.assertEqual(second[:2], ("pending", 2))
        self.assertGreater(second[2] - first[2], first[2] - now)
        self.assertEqual(self.issues(), ["stop-not-enforced"])
        self.assertEqual(receiver.status()["stops"]["lastError"], error)
        # under a minute old: other customers still go through; over a minute: nobody does
        self.assertTrue(self.dispatch(self.text("ABCD-A-TEST234567 hello", "other")))
        with receiver.closing(receiver.database()) as db, db:
            db.execute("UPDATE stop_enforce SET at=?", (int(time.time()) - 61,))
        self.assertFalse(self.dispatch(self.text("ABCD-A-TEST234567 hello again", "other")))
        self.crm.fail = None
        receiver.stop_once(second[2])
        self.assertEqual((self.state(), self.issues()), (["done"], []))
        self.assertNotIn("stops", receiver.status())
        self.assertTrue(self.dispatch(self.text("ABCD-A-TEST234567 and again", "other")))

    def test_f1_crm_error(self):
        self._failure(ProviderRejected("/contacts/lead", 500), "500")

    def test_f2_no_network(self):
        self._failure(URLError("down"), "URLError")

    def test_f3_missing_permission(self):
        self._failure(ProviderRejected("/contacts/lead", 403), "403")

    def test_f4_accepted_but_read_back_still_off(self):
        self._failure("ignored", "InstallationBlocked")

    def test_f5_a_restart_retries_a_pending_row(self):
        self.stop()
        receiver.initialize()
        self.assertEqual(self.state(), ["pending"])
        receiver.stop_once()
        self.assertEqual(self.state(), ["done"])


class Fence(unittest.TestCase):
    def test_f7_only_the_sms_switch_skips_the_install_fence(self):
        class Opener:
            def open(self, request, timeout=None):
                return io.BytesIO(b'{"succeeded": true}')

        with patch.dict(os.environ, {"CAF_LOCATION_ID": "lab", "CAF_API_KEY": "invented"}, clear=True), \
                patch("crm.highlevel.require_fence", side_effect=InstallationBlocked("fence")):
            api = HighLevel("lab")
            api.opener = Opener()
            switch = {"dndSettings": {"sms": {"status": "active"}}}
            self.assertTrue(api.request("PUT", "/contacts/abc123", body=switch))
            for method, path, body in (
                    ("PUT", "/contacts/abc123", {**switch, "firstName": "x"}),
                    ("PUT", "/contacts/abc123", {"dndSettings": {"sms": {}, "email": {}}}),
                    ("PUT", "/contacts/abc123", {"dnd": True}),
                    ("PUT", "/contacts/abc123/tags", switch), ("POST", "/contacts/abc123", switch),
                    ("DELETE", "/contacts/abc123", None), ("POST", "/conversations/messages", {})):
                with self.subTest(method=method, path=path, body=body), \
                        self.assertRaisesRegex(InstallationBlocked, "fence"):
                    api.request(method, path, body=body)


if __name__ == "__main__":
    unittest.main()


class AfterAClaim(StopBase):
    """The bot already owns the contact: a later stop is recorded, switched off in the CRM and told to the owner."""

    external = None  # the CRM's own bot answers

    def claims(self, request):
        """True when the text reaches the claim step; a blocked contact's text never does."""
        result = {"decision": "claimed", "campaignId": "offer", "revision": 1, "code": "ABCD-A-TEST234567",
                  "variant": "A"}
        with patch.object(receiver, "process", return_value=result) as process:
            receiver.dispatch(request)
        return process.called

    def claim(self):
        self.assertTrue(self.claims(self.text("ABCD-A-TEST234567 hello")))
        self.assertEqual(self.issues(), [])

    def test_please_stop_texting_me_after_a_claim(self):
        self.claim()
        self.text("please stop texting me")
        self.assertEqual(self.issues(), ["stop-unclear"])
        receiver.stop_once()
        self.assertEqual((self.sms()["status"], self.sms()["code"]), ("active", dnd.MARK))
        for n in range(3):
            self.assertFalse(self.claims(self.text(f"ABCD-A-TEST234567 hello {n}")))
        receiver.initialize()
        self.assertFalse(self.claims(self.text("ABCD-A-TEST234567 hello again")))
        self.assertEqual(self.issues(), ["stop-unclear"])

    def test_a_plain_stop_after_a_claim_is_told_to_the_owner(self):
        self.claim()
        self.text("STOP")
        self.assertEqual((self.held(), self.issues()), (True, ["stop-unclear"]))
        receiver.stop_once()
        self.assertEqual(self.sms()["status"], "active")
        self.assertFalse(self.claims(self.text("ABCD-A-TEST234567 hello")))
        with receiver.closing(receiver.database()) as db, db:
            inbound.release(db, "lab", "lead")
        self.assertEqual(self.issues(), [])

    def test_an_unclear_text_turns_sms_off_only_for_somebody_the_bot_has(self):
        def blocked():
            with receiver.closing(receiver.database()) as db:
                return inbound.blocked(db, "lab", "lead")

        def unclear():
            self.text("My name is Jordan Blake")
            receiver.stop_once()
            self.assertEqual((blocked(), self.state(), self.issues()), (True, ["done"], ["stop-unclear"]))

        unclear()
        self.assertFalse(self.claims(self.text("ABCD-A-TEST234567 hello")))
        with receiver.closing(receiver.database()) as db, db:
            self.assertEqual(inbound.owner_release(db, "lab", "lead", None), "cleared")  # no CRM to ask
        unclear()
        self.assertEqual(self.crm.calls, [])
        self.text("START", at=time.time() + 1)
        receiver.stop_once()
        self.assertEqual((blocked(), self.state(), self.crm.writes()), (False, [], []))
        self.claim()
        unclear()
        self.assertEqual(self.sms()["status"], "active")
        self.text("please stop texting me", "other")  # asked: off for anybody
        receiver.stop_once()
        self.assertEqual(self.sms("other")["status"], "active")

    def test_settling_one_person_leaves_only_the_others_campaign_named(self):
        with receiver.closing(receiver.database()) as db, db:
            inbound.note_claim(db, "lab", "other")
            for who, kind, campaign in (("lead", "unsure", "one"), ("other", "stop", "two")):
                inbound.screen(db, "lab", who, kind, "x", [{"campaignId": campaign, "revision": 1}])
            for settle, who, left in ((inbound.release, "lead", [("two",)]), (inbound.confirm_stop, "other", [])):
                settle(db, "lab", who)
                self.assertEqual(db.execute("SELECT campaign FROM inbound_issue").fetchall(), left)

    def test_control_a_stop_before_any_claim_raises_no_unclear_notice(self):
        self.text("STOP")
        self.assertEqual((self.held(), self.issues()), (True, []))
