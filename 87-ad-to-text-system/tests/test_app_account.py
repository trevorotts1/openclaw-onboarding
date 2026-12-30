"""L1c: a text HighLevel records under the account's name is claimed with an `inbound-app-account` record.

The whole intake runs: a signed callback -> ghl_ingress.process -> the body posted to Command Center.
tests/fixtures/inbound-app-account.json is the sample both repos share (made-up values, byte for byte).
The owner statement (L1a) still supplies permission and ownership. No network.

Optional: AD_TO_TEXT_CC_SOURCE=<Command Center>/src/lib/ad-to-text/inbound-join.ts also hands the
posted body to Command Center's own join (needs node that runs .ts).
"""
import base64
from contextlib import closing
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import connection
import ghl_ingress
import provider_feed as feed
import receiver
import source_reader
from crm.inbound import blocked, confirm_delivery
from crm.journal import InstallationBlocked

try:
    from crm import owner_policy
except ImportError:  # without IN1-P there is no statement; every claim and the STOP case then fail
    owner_policy = None

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "inbound-app-account.json").read_text())
NOW, LINE, DELIVERY = SAMPLE["nowMs"] / 1000, SAMPLE["routeNumber"], SAMPLE["delivery"]
NAME, APP, SENDER = DELIVERY["recipientLabel"], DELIVERY["conversationProviderId"], DELIVERY["from"]
PHONE5, OTHER_APP, KID = "+12025550133", "provider-other", "SyntheticKid0003"
CC_SOURCE = os.environ.get("AD_TO_TEXT_CC_SOURCE")
NODE = shutil.which("node")
JOIN = """
const {readFileSync} = await import('node:fs')
const {pathToFileURL} = await import('node:url')
const join = (await import(pathToFileURL(process.argv[1]).href)).joinSignedInboundMessage
try { console.log(JSON.stringify({to: join(JSON.parse(readFileSync(0, 'utf8'))).event.to})) }
catch (e) { console.log(JSON.stringify({blocked: e.reason ?? String(e)})) }
"""


REFUSED = (ValueError, InstallationBlocked)  # crm.inbound raises either


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class AppAccountTests(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(volume.cleanup)
        self.root = root = Path(volume.name).resolve()
        root.chmod(0o700)
        patcher = patch.dict(os.environ, {
            "AD_TO_TEXT_PILOT_ONLY": "1", "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead"]),
            "AD_TO_TEXT_LOCATION_ID": "lab", "AD_TO_TEXT_CRM_STATE_DIR": str(root),
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "original", "AD_TO_TEXT_PROVIDER": "ghl",
            "AD_TO_TEXT_COMPANY_ID": "lab-co", "AD_TO_TEXT_WORKSPACE_ID": "sample",
            "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install", "AD_TO_TEXT_TENANT_ID": "lab",
            "CC_PUBLIC_URL": "https://invalid.example", "AD_TO_TEXT_SOURCE_SECRET": "1" * 64,
            "AD_TO_TEXT_SYNC_SCOPES": str(root / "scopes.json"),
            "AD_TO_TEXT_GHL_ROUTES": str(root / "routes.json"),
            "AD_TO_TEXT_GHL_KEYRING": str(root / "keyring.json"),
            "GOHIGHLEVEL_API_KEY": "made-up", "GOHIGHLEVEL_LOCATION_ID": "lab",
            "AD_TO_TEXT_SOURCE_RETENTION_DAYS": "30",
        }, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patched(patch("time.time", lambda: NOW))  # the sample's clock
        identity = feed.installation()
        identity.pop("permissionRevision")
        self.private("identity.json", identity)
        self.configure(pilot=True)

        self.key = Ed25519PrivateKey.generate()
        self.key_record = {
            "kid": KID, "algorithm": "Ed25519", "active": True, "expiresAt": int(time.time()) + 3600,
            "publicKey": self.key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()}
        self.private("keyring.json", {"keys": {KID: self.key_record}})

        self.new_text()
        self.earlier = []               # other rows in the thread
        self.listed = {}                # changes to the conversation-list row only
        self.signed_copy = {}           # changes to the signed callback only
        self.measured = False           # True: the signed copy as HighLevel really sends it
        self.contact = {"id": "lead", "locationId": "lab", "phone": SENDER, "dnd": False, "dndSettings": {}}
        self.calls = []
        for target in ("crm.highlevel.HighLevel", "source_reader.HighLevel"):
            self.patched(patch(target, lambda location: self))
        if owner_policy:
            self.patched(patch.object(owner_policy, "HighLevel", lambda location: self, create=True))
        for target in ("source_reader.registered_number", "crm.registered_lines.registered_number"):
            self.patched(patch(target, self.registered_number))
        # No private source and nothing pushes a snapshot: that is today's product.
        self.patched(patch.object(source_reader, "take_snapshot",
                                  side_effect=ValueError("Current independent policy required")))
        if owner_policy:
            with contextlib.redirect_stdout(io.StringIO()):  # the L1a statement, as the owner records it
                owner_policy.main(["record", "--campaign", "offer", "--revision", "1", "--line", LINE,
                                   "--contact", "lead", "--stated-by", "Owner Name",
                                   "--approval-ref", "approval-1"])

    # ---- fakes -------------------------------------------------------------------------------------

    def patched(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def private(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def configure(self, pilot, contacts=("lead",), read="managed", also=()):
        """also: further live campaigns as (campaign, number, prefix)."""
        os.environ["AD_TO_TEXT_PILOT_ONLY"] = "1" if pilot else "0"
        os.environ["AD_TO_TEXT_PILOT_CONTACT_IDS"] = json.dumps(list(contacts) if pilot else [])
        self.route = {"locationId": "lab", "campaignId": "offer", "revision": 1, "number": LINE,
                      "pilot": pilot, "messageRead": read, "prefix": "ABCD", "enabled": True,
                      "expiresAt": int(time.time()) + 3600, "observedAt": int(time.time()),
                      "evidenceRef": "route-evidence",
                      "adText": "Hi! I saw your ad. Can you tell me more?"}
        routes = [self.route, *({**self.route, "campaignId": c, "number": n, "prefix": x} for c, n, x in also)]
        self.private("scopes.json", [{"locationId": "lab", "provider": "ghl", "campaignId": r["campaignId"],
                                      "pilot": pilot} for r in routes])
        self.private("routes.json", {"scope": feed.installation(), "campaigns": routes})

    def record(self, mid, at, **changes):
        return {**SAMPLE["crmRecordAsRead"], "id": mid, "dateAdded": iso(at), "dateUpdated": iso(at), **changes}

    def new_text(self, **changes):
        self.at = time.time() - 2
        self.hello = {**SAMPLE["crmRecordAsRead"], **changes}

    def request(self, method, path, **options):
        assert method == "GET", "read only: " + method + " " + path
        self.calls.append(path)
        rows = sorted([self.hello, *self.earlier], key=lambda r: r["dateAdded"], reverse=True)
        if path.startswith("/conversations/messages/"):
            return {"message": dict(next(r for r in [self.hello, *self.earlier]
                                         if r["id"] == path.rsplit("/", 1)[1]))}
        if path == "/contacts/lead":
            return {"contact": dict(self.contact)}
        if path == "/conversations/thread":
            return {"conversation": {"id": "thread", "locationId": "lab", "contactId": "lead"}}
        if path == "/conversations/search":
            return {"conversations": [{"id": "thread", "locationId": "lab", "contactId": "lead"}], "total": 1}
        assert path == "/conversations/thread/messages", "unexpected read " + path
        return {"messages": {"messages": [{**r, **(self.listed if r["id"] == "hello" else {})} for r in rows],
                             "nextPage": False, "lastMessageId": "oldest"}}

    def registered_number(self, location, number, *, pilot=None):
        return {"phoneNumber": number, "locationId": location, "channel": "SMS", "registrationDigest": "r" * 64}

    # ---- the action --------------------------------------------------------------------------------

    def callback(self):
        """The signed InboundMessage for the hello."""
        event = {"type": "InboundMessage", **{k: self.hello[k] for k in (
            "locationId", "contactId", "conversationId", "direction", "from", "to", "dateAdded", "body",
            "conversationProviderId") if k in self.hello},
            "messageId": "hello", "messageType": "SMS", **self.signed_copy}
        if self.measured:  # no `to`, no `from`, type "Custom"
            event = {**SAMPLE["signedAsMeasured"], **{k: self.hello[k] for k in (
                "dateAdded", "body", "conversationProviderId") if k in self.hello}, **self.signed_copy}
        raw = json.dumps(event, separators=(",", ":")).encode()
        return raw, base64.b64encode(self.key.sign(raw)).decode()

    def intake(self):
        """("claim", posted body, snapshot) or (the refusal's words, None, None)."""
        posted, seen = [], []
        real = source_reader.snapshot

        def read(identity, route):
            seen.append(real(identity, route))
            return seen[-1]

        def submit(envelope):
            posted.append(envelope["signedInbound"])
            return {"decision": "observed"}

        raw, signature = self.callback()
        self.calls.clear()
        with patch.object(ghl_ingress, "snapshot", read), \
                patch.object(ghl_ingress, "submit_signed_inbound", submit):
            try:
                ghl_ingress.process(raw, signature, KID, "offer")
            except (ValueError, KeyError, InstallationBlocked) as error:
                return str(error) or type(error).__name__, None, None
        return "claim", posted[0], seen[0]

    def claimable(self):
        """A claim Command Center would act on: posted, reply permitted, no other owner."""
        outcome, body, _ = self.intake()
        return bool(outcome == "claim" and body["permission"]["replyPermitted"]
                    and body["ownership"]["owner"] == "none"), outcome

    def assert_claimable(self):
        ok, outcome = self.claimable()
        self.assertTrue(ok, "the good text to the named line was not claimable: " + outcome)

    def refused_after(self, change):
        """The control claims first, so a refusal cannot pass just because nothing ever claims."""
        self.assert_claimable()
        change()
        ok, _ = self.claimable()
        self.assertFalse(ok, "claimed although it must not be")

    def confirm(self, delivery, record=None):
        """crm.inbound's own check of a delivery record, apart from how it was read."""
        record = record or SAMPLE["crmRecordAsRead"]
        observed = {"message": {"evidenceRef": "ghl:message:x", "record": record},
                    "line": {"evidenceRef": "ghl:line:x"}, "delivery": delivery}
        original = {**SAMPLE["signed"], "to": record["to"]}
        confirm_delivery(original, {**original, "to": LINE}, observed, self.route)

    # ---- (a) the claim -----------------------------------------------------------------------------

    def test_an_app_text_is_claimed_with_the_shared_record(self):
        outcome, body, observed = self.intake()
        self.assertEqual(outcome, "claim")
        delivery = body["delivery"]
        self.assertEqual({**delivery, "evidenceRef": None}, {**DELIVERY, "evidenceRef": None})
        self.assertNotIn("to", delivery)  # no number is claimed to have received it
        self.assertEqual(len({delivery["evidenceRef"], body["message"]["evidenceRef"],
                              observed["line"]["evidenceRef"], body["conversation"]["evidenceRef"]}), 4)
        self.assertIn("/conversations/messages/hello", self.calls)    # the two separate reads
        self.assertIn("/conversations/thread/messages", self.calls)
        self.assertNotIn("customFields", " ".join(self.calls))        # no line list
        posted = body["message"]["record"]                            # posted with the route number, as on main
        self.assertEqual(posted, {k: SAMPLE["crmRecordAsPosted"][k] for k in posted})
        for name in ("permission", "ownership"):
            self.assertEqual({k: body[name][k] for k in SAMPLE[name]}, SAMPLE[name])
        self.assertEqual(json.loads(body["rawBody"])["to"], NAME)
        permission = body["permission"]
        self.assertEqual((permission["replyPermitted"], permission["receivingNumber"],
                          body["ownership"]["owner"]), (True, LINE, "none"))
        self.assertNotIn("received on", json.dumps(body).lower())     # (f)
        saved = json.loads((self.root / "owner-statements" / "offer.json").read_text())["payload"]
        self.assertNotIn(NAME, json.dumps(saved))

    def test_the_delivery_evidence_comes_from_the_second_read(self):
        self.assert_claimable()
        first = self.intake()[1]["delivery"]["evidenceRef"]
        self.listed = {"status": "read"}  # only the conversation read differs, in an unbound field
        self.assertNotEqual(self.intake()[1]["delivery"]["evidenceRef"], first)

    def test_command_centers_own_join_accepts_the_same_body(self):
        outcome, body, _ = self.intake()
        self.assertEqual(outcome, "claim")
        if not (CC_SOURCE and NODE):
            self.skipTest("set AD_TO_TEXT_CC_SOURCE to run Command Center's join")
        route = {k: self.route[k] for k in ("locationId", "campaignId", "revision", "number", "pilot",
                                            "messageRead")}
        given = {**{k: body[k] for k in ("rawBody", "signature", "kid", "message", "conversation", "delivery")},
                 "key": self.key_record, "route": route, "nowMs": SAMPLE["nowMs"]}

        def join(value):
            done = subprocess.run([NODE, "--input-type=module", "-e", JOIN, CC_SOURCE],
                                  input=json.dumps(value), capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            return json.loads(done.stdout.strip().splitlines()[-1])

        self.assertEqual(join(given), {"to": LINE})
        wrong = {**given, "delivery": {**body["delivery"], "recipientLabel": "Other Store"}}
        self.assertIn("blocked", join(wrong))  # the join really looked
        self.measured = True
        outcome, body, _ = self.intake()
        self.assertEqual(outcome, "claim")
        self.assertEqual(join({**given, **{k: body[k] for k in (
            "rawBody", "signature", "kid", "message", "conversation", "delivery")}}), {"to": LINE})

    # ---- (b) no claim ------------------------------------------------------------------------------

    def test_an_empty_provider_id_is_not_claimed(self):
        for label, signed, record in (("both", True, True), ("signed", True, False), ("record", False, True)):
            with self.subTest(empty=label):
                self.signed_copy = {}
                self.new_text()

                def change():
                    if record:
                        self.hello["conversationProviderId"] = ""
                    self.signed_copy = {"conversationProviderId": "" if signed else APP}
                self.refused_after(change)

    def test_the_signed_copy_and_the_record_must_agree(self):
        for label, change in (("app", {"conversationProviderId": OTHER_APP}), ("name", {"to": "Other Store"}),
                              ("sender", {"from": PHONE5}), ("time", {"dateAdded": iso(NOW + 3)})):
            with self.subTest(differs=label):
                self.signed_copy = {}
                self.refused_after(lambda: self.signed_copy.update(change))

    def test_a_record_naming_another_recipient_than_the_signed_copy_is_not_claimed(self):
        def change():
            self.new_text(to="Other Store")     # both reads
            self.signed_copy = {"to": NAME}
        self.refused_after(change)

    def test_the_two_reads_must_agree(self):
        for field, value in (("locationId", "elsewhere"), ("contactId", "other"), ("conversationId", "other"),
                             ("from", PHONE5), ("to", "Other Store"), ("conversationProviderId", OTHER_APP),
                             ("direction", "outbound"), ("dateAdded", iso(NOW + 3)),
                             ("messageType", "TYPE_EMAIL")):
            with self.subTest(differs=field):
                self.listed = {}
                also = {"type": 3} if field == "messageType" else {}
                self.refused_after(lambda: self.listed.update({field: value, **also}))

    def test_a_text_to_a_different_number_is_not_claimed(self):
        self.refused_after(lambda: self.new_text(to=PHONE5))

    def test_two_route_numbers_at_the_location_are_not_claimed(self):
        self.refused_after(lambda: self.configure(pilot=True, also=(("second", PHONE5, "EFGH"),)))

    def test_a_route_that_is_not_managed_is_not_claimed(self):
        for read in ("message", "conversation"):
            with self.subTest(read=read):
                self.configure(pilot=True)
                self.refused_after(lambda: self.configure(pilot=True, read=read))

    def test_a_code_that_names_no_campaign_is_not_claimed(self):
        self.refused_after(lambda: self.new_text(body="ZZZZ-hello"))

    def test_a_code_that_names_two_campaigns_is_not_claimed(self):
        self.refused_after(lambda: self.configure(pilot=True, also=(("second", LINE, "ABCD"),)))

    def test_without_the_owner_statement_nothing_is_claimed(self):
        self.refused_after(lambda: owner_policy.withdraw("offer"))

    def test_outside_a_one_contact_pilot_nothing_changes(self):
        for pilot, contacts in ((False, ()), (True, ("lead", "second"))):
            with self.subTest(pilot=pilot, contacts=contacts):
                self.configure(pilot=True)
                self.refused_after(lambda: self.configure(pilot, contacts))

    def test_a_private_source_still_wins(self):
        self.assert_claimable()
        os.environ["AD_TO_TEXT_READBACK_URL"] = "https://source.invalid/read"
        with patch.object(source_reader, "request_read",
                          side_effect=InstallationBlocked("private source asked")) as source:
            self.assertEqual(self.intake()[0], "private source asked")
        source.assert_called_once()

    def test_do_not_disturb_and_an_earlier_stop_beat_the_claim(self):
        self.assert_claimable()
        for label, contact, earlier, flag in (
                ("do not disturb", {"dnd": True}, [], "globalDnd"),
                ("sms spelling", {"dndSettings": {"sms": {"status": "permanent"}}}, [], "smsDnd"),
                ("sms active, dnd false", {"dnd": False, "dndSettings": {"sms": {"status": "active"}}}, [],
                 "smsDnd"),
                ("SMS spelling", {"dndSettings": {"SMS": {"status": "active"}}}, [], "smsDnd"),
                ("earlier stop", {}, [self.record("stop", self.at - 60, body="STOP")], "smsOptOut")):
            with self.subTest(label):
                saved, self.earlier = dict(self.contact), earlier
                self.contact.update(contact)
                outcome, body, _ = self.intake()
                self.contact, self.earlier = saved, []
                self.assertEqual(outcome, "claim")
                self.assertEqual((body["permission"]["replyPermitted"], body["permission"][flag]),
                                 (False, True))

    # ---- the signed copy as measured: "Custom", no `to`, no `from` ----------------------------------

    def test_the_measured_copy_is_claimed_with_the_shared_record(self):
        self.measured = True
        outcome, body, _ = self.intake()
        self.assertEqual(outcome, "claim")
        self.assertEqual({**body["delivery"], "evidenceRef": None}, {**DELIVERY, "evidenceRef": None})
        posted = body["message"]["record"]
        self.assertEqual(posted, {k: SAMPLE["crmRecordAsPosted"][k] for k in posted})
        raw = json.loads(body["rawBody"])
        self.assertEqual((raw["messageType"], "to" in raw, "from" in raw), ("Custom", False, False))
        for empty in (None, "", {}):
            with self.subTest(not_given=empty):
                self.signed_copy = {"to": empty, "from": empty}
                self.assert_claimable()

    def test_the_measured_copy_is_refused_for_each_fault(self):
        self.measured = True

        def both(**changes):
            return lambda: self.hello.update(changes)

        def signed(**changes):
            return lambda: self.signed_copy.update(changes)

        def no_provider():
            self.hello["conversationProviderId"] = ""

        def normal_record():
            self.hello.update(to=LINE, messageType="TYPE_SMS", type=2)
            del self.hello["conversationProviderId"]
            self.signed_copy["conversationProviderId"] = APP

        def signed_empty_on_type_2():
            self.hello.update(messageType="TYPE_SMS", type=2)
            self.signed_copy.update({"to": {}, "from": {}})

        for label, change in (
                ("empty provider id", no_provider), ("record not kind 20", normal_record),
                ("name on a record not kind 20", both(messageType="TYPE_SMS", type=2)),
                ("provider id differs", signed(conversationProviderId=OTHER_APP)),
                ("reads disagree", lambda: self.listed.update(to="Other Store")),
                ("reads disagree on sender", lambda: self.listed.update({"from": PHONE5})),
                ("phone-like recipient", both(to="Store 202-555-0100")),
                ("another number", both(to=PHONE5)),
                ("sender is not the contact's phone", both(**{"from": PHONE5})),
                ("signed to differs", signed(to="Other Store")),
                ("signed from differs", signed(**{"from": PHONE5})),
                ("two route numbers", lambda: self.configure(pilot=True, also=(("second", PHONE5, "EFGH"),))),
                ("not managed", lambda: self.configure(pilot=True, read="conversation")),
                ("plain SMS, no to", signed(messageType="SMS", **{"from": SENDER})),
                ("plain SMS, no from", signed(messageType="SMS", to=NAME)),
                ("plain SMS, {} to", signed(messageType="SMS", **{"to": {}, "from": SENDER})),
                ("plain SMS, {} from", signed(messageType="SMS", to=NAME, **{"from": {}})),
                ("{} on a record not kind 20", signed_empty_on_type_2),
                ("non-empty object to", signed(to={"label": NAME})),
                ("non-empty object from", signed(**{"from": {"label": SENDER}}))):
            with self.subTest(label):
                self.configure(pilot=True)
                self.new_text()
                self.listed, self.signed_copy = {}, {}
                self.refused_after(change)

    def test_a_sender_other_than_the_contacts_phone_posts_nothing(self):
        # Not merely reply-not-permitted: the signed copy names no sender, so nothing is posted at all.
        self.measured = True
        self.assert_claimable()
        self.hello["from"] = PHONE5
        self.assertNotEqual(self.intake()[0], "claim")

    def test_the_old_kind_needs_a_signed_to(self):
        record = SAMPLE["crmRecordAsRead"]
        observed = {"message": {"evidenceRef": "ghl:message:x", "record": record},
                    "line": {"evidenceRef": "ghl:line:x"}, "delivery": dict(DELIVERY)}
        copy = SAMPLE["signedAsMeasured"]
        confirm_delivery(copy, {**copy, "to": LINE}, observed, self.route)  # control
        with self.assertRaises(REFUSED):
            confirm_delivery(copy, {**copy, "to": LINE},
                             {**observed, "delivery": {**DELIVERY, "kind": "inbound-sms-destination", "to": LINE}},
                             self.route)

    def test_a_measured_stop_is_stored_from_the_signed_copy_alone(self):
        self.measured = True
        cases = [(body, status, empty) for body, status in (("STOP", None), ("", "opt_out"))
                 for empty in ("missing", None, "")]
        if owner_policy:
            owner_policy.withdraw("offer")  # no owner statement
        receiver.initialize()
        for number, (body, status, empty) in enumerate(cases):
            for source in (None, "https://source.invalid/read"):
                with self.subTest(body=body, status=status, empty=empty, private_source=source):
                    self.new_text(body=body)
                    mid = "stop%d%s" % (number, "p" if source else "")
                    self.signed_copy = {"messageId": mid, **({"status": status} if status else {}),
                                        **({} if empty == "missing" else {"to": empty, "from": empty})}
                    posted = []

                    def post(action, data, *args, **kwargs):
                        posted.append((action, data))
                        return {"decision": "record-only"}

                    if source:
                        os.environ["AD_TO_TEXT_READBACK_URL"] = source
                    raw, signature = self.callback()
                    self.calls.clear()
                    with patch.object(connection, "post", post):
                        receiver.enqueue(raw, signature, KID)
                        self.assertTrue(receiver.maintain())
                    os.environ.pop("AD_TO_TEXT_READBACK_URL", None)
                    self.assertEqual([action for action, _ in posted], ["events/inbound"])
                    self.assertEqual({k: posted[0][1][k] for k in ("optOut", "suppressed", "observationOnly",
                                                                   "to", "messageId")},
                                     {"optOut": True, "suppressed": True, "observationOnly": True,
                                      "to": LINE, "messageId": mid})
                    self.assertEqual(self.calls, [])  # nothing was read
                    with closing(receiver.database()) as db:
                        self.assertEqual(db.execute("SELECT state FROM webhook WHERE key=?", (receiver.event_key(
                            {"locationId": "lab", "messageId": mid}),)).fetchall(), [("record-only",)])

    def test_a_follow_up_without_a_code_stores_the_crm_side_opt_out(self):
        # Observation-only: the body posted to Command Center carries what only the CRM knows.
        receiver.initialize()
        number = 0
        for what, record, contact, expected in (
                ("plain", {}, {}, (False, False)),
                ("do not disturb", {}, {"dnd": True}, (True, False)),
                ("opted out on the record", {"status": "opt_out"}, {}, (True, True))):
            for measured in (False, True):  # False is the control: the copy names both parties
                with self.subTest(what, measured=measured):
                    number += 1
                    mid, self.measured = "follow%d" % number, measured
                    self.new_text(id=mid, body="hello there", **record)
                    self.signed_copy, saved = {"messageId": mid}, dict(self.contact)
                    self.contact.update(contact)
                    posted = []

                    def post(action, data, *args, **kwargs):
                        posted.append(data)
                        return {"decision": "record-only"}

                    raw, signature = self.callback()
                    with patch.object(connection, "post", post):
                        receiver.enqueue(raw, signature, KID)
                        try:
                            receiver.maintain()
                        except Exception as error:
                            self.fail("the follow-up stored nothing: " + str(error))
                        finally:
                            self.contact = saved
                    self.assertEqual([(d["suppressed"], d["optOut"], d["replyPermitted"], d["observationOnly"])
                                      for d in posted], [(*expected, False, True)])

    def test_the_observed_copy_of_the_approved_ad_text_holds_nobody(self):
        ad = "Hi! I saw your ad about zzqx roofing."
        self.route["adText"] = ad
        self.private("routes.json", {"scope": feed.installation(), "campaigns": [self.route]})
        receiver.initialize()
        self.measured = True
        for mid, body, held in (("ad", ad, False), ("other", "buzz somebody else", True)):
            with self.subTest(mid):
                self.new_text(id=mid, body=body + "\nHere's my priority code: ABCD-A-TEST234567")
                self.signed_copy = {"messageId": mid}
                raw, signature = self.callback()
                with patch.object(connection, "post", lambda *a, **k: {"decision": "record-only"}):
                    ghl_ingress.process(raw, signature, KID, "offer", observe=True)
                with closing(feed.database()) as db:
                    self.assertEqual(blocked(db, "lab", "lead"), held)

    # ---- the automation's guard call, which has no message id and no conversation id ----------------

    def guard(self, **changes):
        request = {"campaignId": "offer", "revision": 1, "pilot": True, "to": LINE, "locationId": "lab",
                   "contactId": "lead", "conversationId": "", "messageId": "", **changes}
        posted = []

        def submit(envelope):
            posted.append(envelope["signedInbound"])
            return {"decision": "claimed", "campaignId": "offer", "revision": 1, "code": "c", "variant": "A"}

        with patch.object(ghl_ingress, "submit_signed_inbound", submit):
            try:
                answer = receiver.guard_response(request)["decision"]
            except (ValueError, KeyError, InstallationBlocked):
                answer = "refused"
        return answer, [json.loads(body["rawBody"])["messageId"] for body in posted]

    def test_a_blank_id_guard_call_claims_the_oldest_waiting_copy_for_exactly_that_scope(self):
        self.measured = True
        receiver.initialize()
        raw, signature = self.callback()
        receiver.enqueue(raw, signature, KID)
        self.earlier = [self.record("hello2", self.at)]
        self.signed_copy = {"messageId": "hello2"}
        raw, signature = self.callback()
        receiver.enqueue(raw, signature, KID)
        for label, wrong in (("contact", {"contactId": "other"}), ("campaign", {"campaignId": "second"}),
                             ("revision", {"revision": 2}), ("number", {"to": PHONE5}),
                             ("thread", {"conversationId": "other"}), ("message", {"messageId": "other"}),
                             ("location", {"locationId": "elsewhere"})):
            with self.subTest(wrong=label):
                answer, posted = self.guard(**wrong)
                self.assertNotEqual(answer, "claimed")
                self.assertEqual(posted, [])
        self.assertEqual(self.guard(), ("claimed", ["hello"]))
        self.assertEqual(self.guard(messageId=None, conversationId=None), ("claimed", ["hello2"]))
        self.assertEqual(self.guard()[1], [])

    def test_an_unfilled_id_placeholder_is_blank_and_no_other_text_is(self):
        self.measured = True
        receiver.initialize()
        raw, signature = self.callback()
        receiver.enqueue(raw, signature, KID)
        unfilled = {"messageId": "{{message.id}}", "conversationId": "{{conversation.id}}"}
        for label, wrong in (("swapped", {"messageId": "{{conversation.id}}", "conversationId": "{{message.id}}"}),
                             ("spaced", {"messageId": "{{ message.id }}"}),
                             ("padded", {"conversationId": "{{conversation.id}} "}),
                             ("other field", {"messageId": "{{contact.id}}"}),
                             ("contact", {"contactId": "{{contact.id}}"}),
                             ("campaign", {"campaignId": "{{message.id}}"}),
                             ("revision", {"revision": 2}), ("number", {"to": PHONE5})):
            with self.subTest(wrong=label):
                answer, posted = self.guard(**{**unfilled, **wrong})
                self.assertNotEqual(answer, "claimed")
                self.assertEqual(posted, [])
        self.assertEqual(self.guard(**unfilled), ("claimed", ["hello"]))

    def test_a_blank_thread_id_alone_is_ignored(self):
        self.measured = True
        receiver.initialize()
        raw, signature = self.callback()
        receiver.enqueue(raw, signature, KID)
        self.assertEqual(self.guard(messageId="hello"), ("claimed", ["hello"]))

    def test_the_code_in_an_email_chat_or_social_message_starts_nothing(self):
        # The automation starts on the code alone, so the receiver keeps the other channels out.
        receiver.initialize()
        for label in ("Email", "Live_Chat", "WhatsApp", "FB", "IG", "GMB"):
            self.signed_copy = {"messageType": label}
            raw, signature = self.callback()
            receiver.enqueue(raw, signature, KID)
            with self.subTest(signed=label), closing(receiver.database()) as db:
                self.assertEqual(db.execute("SELECT key FROM webhook").fetchall(), [])
        self.assertEqual(self.guard(), ("review", []))
        for kind, label in ((3, "TYPE_EMAIL"), (29, "TYPE_LIVE_CHAT"), (11, "TYPE_FACEBOOK"), (3, "TYPE_CUSTOM_SMS")):
            with self.subTest(record=label, type=kind):
                self.signed_copy = {}
                self.new_text()
                self.refused_after(lambda: self.new_text(messageType=label, type=kind))

    # ---- the record itself (crm/inbound.py) --------------------------------------------------------

    def test_the_record_check_takes_the_shared_sample_and_refuses_each_fault(self):
        self.confirm(dict(DELIVERY))  # control: accepted as it stands, with no number
        faults = {"channel": "Email", "direction": "outbound", "kind": "something-else",
                  "recipientLabel": "Other Store", "evidenceRef": "ghl:message:x",
                  "dateAdded": iso(NOW - 4), "observedAtMs": SAMPLE["nowMs"] - 121_000,
                  "locationId": "elsewhere", "messageId": "other", "conversationId": "other",
                  "contactId": "other", "from": PHONE5, "conversationProviderId": OTHER_APP,
                  "to": LINE, "extra": "anything"}  # exactly the thirteen keys
        for field, value in faults.items():
            with self.subTest(wrong=field), self.assertRaises(REFUSED):
                self.confirm({**DELIVERY, field: value})
        with self.subTest("evidence shared with the line"), self.assertRaises(REFUSED):
            self.confirm({**DELIVERY, "evidenceRef": "ghl:line:x"})
        phone_like = "Store 202-555-0100"
        with self.subTest("a name that looks like a phone"), self.assertRaises(REFUSED):
            self.confirm({**DELIVERY, "recipientLabel": phone_like}, {**SAMPLE["crmRecordAsRead"], "to": phone_like})

    # ---- (c) the old kind still demands the number -------------------------------------------------

    def test_the_old_kind_still_demands_the_number(self):
        old = {**DELIVERY, "kind": "inbound-sms-destination"}
        self.confirm({**old, "to": LINE})  # control
        for label, record in (("missing", old), ("other", {**old, "to": PHONE5}), ("name", {**old, "to": NAME})):
            with self.subTest(number=label), self.assertRaises(REFUSED):
                self.confirm(record)

    # ---- (e) a STOP under the account's name (PILOT-GATE row A20) ----------------------------------

    def test_a_stop_under_the_account_name_reaches_our_stop_record_and_starts_no_bot(self):
        posted = []

        def post(action, data, *args, **kwargs):
            posted.append((action, data))
            return {"decision": "record-only"}

        self.new_text(body="STOP")  # no campaign code: a real STOP carries none
        raw, signature = self.callback()
        with patch.object(connection, "post", post):
            receiver.initialize()                    # as the running receiver does at start
            receiver.enqueue(raw, signature, KID)   # the receiver's own entry and worker
            try:
                receiver.maintain()
            except Exception as error:
                self.fail("the STOP never reached our stop record: " + str(error))
            self.assertEqual([action for action, _ in posted], ["events/inbound"])
            event = posted[0][1]
            self.assertEqual({k: event[k] for k in ("optOut", "suppressed", "replyPermitted", "observationOnly",
                                                    "to", "contactId", "messageId", "campaignId")},
                             {"optOut": True, "suppressed": True, "replyPermitted": False,
                              "observationOnly": True, "to": LINE, "contactId": "lead", "messageId": "hello",
                              "campaignId": "offer"})
            with closing(receiver.database()) as db:
                self.assertEqual(db.execute("SELECT state FROM webhook").fetchall(), [("record-only",)])
            # the workflow's own guard call for the same text can claim nothing
            answer = receiver.dispatch({"campaignId": "offer", "revision": 1, "pilot": True, "to": LINE,
                                        "locationId": "lab", "contactId": "lead", "conversationId": "thread",
                                        "messageId": "hello"})
            self.assertNotIn(answer["decision"], ("claimed", "handoff"))
            self.assertEqual(len(posted), 1)
            self.assertNotIn("received on", json.dumps(posted).lower())  # (f)

    # ---- (d) a normal text -------------------------------------------------------------------------

    def normal_text(self):
        """A text to the number itself: an ordinary SMS, not through the app."""
        self.new_text(to=LINE, messageType="TYPE_SMS", type=2)
        del self.hello["conversationProviderId"]

    def test_a_normal_number_text_behaves_as_before(self):
        self.assert_claimable()  # control
        self.normal_text()
        self.assertIn("independent policy required", self.intake()[0])  # managed route: as on main
        self.configure(pilot=True, read="message")  # the L1a number path
        outcome, body, _ = self.intake()
        self.assertEqual(outcome, "claim")
        self.assertIsNone(body.get("delivery"))


    # ---- a STOP or a CRM opt-out record has no age limit and is retried until confirmed -------------

    def clock(self):
        """A clock the test can move; receiver.initialize() as the running receiver does at start."""
        now = [NOW]
        self.patched(patch("time.time", lambda: now[0]))
        receiver.initialize()
        return now

    def aged(self, mid, age, **changes):
        """A text `age` seconds old; its signed copy and CRM record agree."""
        self.new_text(id=mid, dateAdded=iso(time.time() - age), **changes)
        self.signed_copy = {"messageId": mid, **({"status": changes["status"]} if "status" in changes else {})}

    def deliver(self, answers=()):
        """Run the receiver's worker until it is idle. answers: what Command Center says, in order."""
        posted, answers = [], list(answers)

        def post(action, data, *args, **kwargs):
            posted.append(data)
            answer = answers.pop(0) if answers else "record-only"
            if answer == "down":
                raise ConnectionError("Command Center is down")
            return {"decision": answer}

        with patch.object(connection, "post", post):
            for _ in range(5):
                try:
                    if not receiver.maintain():
                        break
                except (ValueError, InstallationBlocked, ConnectionError):
                    pass
        return posted

    def arrive(self):
        raw, signature = self.callback()
        receiver.enqueue(raw, signature, KID)

    def rows(self):
        with closing(receiver.database()) as db:
            return [r[0] for r in db.execute("SELECT state FROM webhook ORDER BY rowid")]

    def test_a_late_stop_or_crm_opt_out_is_handed_on_however_old(self):
        self.clock()
        cases = (("app copy STOP", True, "managed", {"body": "STOP"}),
                 ("opt_out status", True, "managed", {"body": "", "status": "opt_out"}),
                 ("number STOP", False, "message", {"body": "STOP", "to": LINE, "messageType": "TYPE_SMS",
                                                    "type": 2, "conversationProviderId": None}),
                 ("CRM record only", True, "managed", {"body": "hello there"}))
        for number, (what, measured, read, changes) in enumerate(cases):
            with self.subTest(what):
                self.configure(pilot=True, read=read)
                self.measured = measured
                self.aged("late%d" % number, 3 * 86400, **changes)
                if what == "CRM record only":  # the signed copy shows nothing; only the record does
                    self.hello["status"] = "opt_out"
                if what == "number STOP":
                    del self.hello["conversationProviderId"]
                self.arrive()
                posted = self.deliver()
                self.assertEqual([(d["messageId"], d["optOut"], d["replyPermitted"], d["observationOnly"])
                                  for d in posted], [("late%d" % number, True, False, True)])
                self.assertEqual(self.rows()[-1], "record-only")

    def test_a_late_ordinary_text_is_never_posted_or_claimed(self):
        self.clock()
        for number, (measured, age) in enumerate(((True, 121), (False, 3600))):
            with self.subTest(age=age):
                self.measured = measured
                self.aged("old%d" % number, age)
                self.arrive()
                self.assertEqual(self.guard(messageId="old%d" % number, conversationId="thread")[1], [])
                self.assertEqual(self.deliver(), [])
                self.assertEqual(self.rows()[-1], "missed")
                self.assertEqual(self.guard(messageId="old%d" % number, conversationId="thread")[1], [])

    def test_a_stop_is_retried_until_confirmed_and_survives_a_restart(self):
        now = self.clock()
        self.measured = True
        self.aged("stopped", 2, body="STOP")
        self.arrive()
        self.assertEqual(len(self.deliver(["down"])), 1)  # one attempt, then it waits
        self.assertEqual(self.rows(), ["stop"])
        for wait, answer in ((600, "review"), (3600, "down"), (40 * 86400, "down")):  # past every clean-up
            now[0] += wait
            self.key_record["expiresAt"] = int(now[0]) + 3600  # as the key refresh keeps it
            self.private("keyring.json", {"keys": {KID: self.key_record}})
            self.route.update(expiresAt=int(now[0]) + 3600, observedAt=int(now[0]))
            self.private("routes.json", {"scope": feed.installation(), "campaigns": [self.route]})
            receiver.initialize()
            self.assertEqual(len(self.deliver([answer])), 1, answer)
            self.assertEqual(self.rows(), ["stop"])
        now[0] += 301
        self.assertEqual([d["optOut"] for d in self.deliver()], [True])
        self.assertEqual(self.rows(), [])  # confirmed, and past retention, so cleaned up
        self.assertEqual(self.deliver(), [])

    def test_a_crm_opt_out_found_on_a_follow_up_is_retried_after_the_window(self):
        now = self.clock()
        for number, first in enumerate(("down", "review")):
            with self.subTest(first):
                self.measured = True
                self.aged("record%d" % number, 2, body="hello there", status="opt_out")
                del self.signed_copy["status"]  # only the CRM record says opted out
                self.arrive()
                self.assertEqual(len(self.deliver([first])), 1)
                self.assertEqual(self.rows()[-1], "stop")
                now[0] += 600
                self.assertEqual([d["optOut"] for d in self.deliver()], [True])
                self.assertEqual(self.rows()[-1], "record-only")

    def test_an_opted_out_record_on_the_guard_claim_is_retried(self):
        now = self.clock()
        self.measured = True
        for number, answer in enumerate(("down", "review")):
            with self.subTest(answer):
                mid = "claim%d" % number
                self.aged(mid, 2)
                self.hello["status"] = "opt_out"
                self.arrive()

                def submit(envelope):
                    if answer == "down":
                        raise InstallationBlocked("Command Center is down")
                    return {"decision": answer}

                with patch.object(ghl_ingress, "submit_signed_inbound", submit):
                    try:
                        receiver.guard_response({"campaignId": "offer", "revision": 1, "pilot": True, "to": LINE,
                                                 "locationId": "lab", "contactId": "lead",
                                                 "conversationId": "thread", "messageId": mid})
                    except InstallationBlocked:
                        pass
                self.assertEqual(self.rows()[-1], "stop")
                now[0] += 10
                self.assertEqual([(d["optOut"], d["observationOnly"]) for d in self.deliver()], [(True, True)])

    def test_a_reused_id_never_drops_a_stop(self):
        self.clock()
        self.measured = True
        for first, second in (("STOP", "hello there"), ("hello there", "STOP")):
            with self.subTest(first=first):
                mid = "reused-" + first.split()[0]
                for body in (first, second, second):
                    self.aged(mid, 2, body=body)
                    self.arrive()
                posted = self.deliver()
                self.assertEqual([(d["messageId"], d["body"]) for d in posted if d["optOut"]], [(mid, "STOP")])

if __name__ == "__main__":
    unittest.main()
