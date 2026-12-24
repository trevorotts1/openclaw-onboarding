"""F62 page matched to an ad or a reference page: the ad match brief, its rows F62-A1 to F62-A7 and the
hand-over of the promise to Skill 71 (D08 conversion check and D11 look standard).

Every company, word and address here is fictional and TEST-ONLY (client-a, example.com, example.test).
No test calls an ad platform, fetches a page or opens a browser: F06's intake, F02's access report and the
host are stand-ins, the reference page is a saved file, and D08's phone screen is a stand-in dict.
"""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
REPOSITORY = ENGINE.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))
CONVERSION = REPOSITORY / "shared-utils" / "signature_launch" / "design" / "conversion"
if str(CONVERSION) not in sys.path:
    sys.path.insert(0, str(CONVERSION))
SKILL71 = REPOSITORY / "71-blackceo-signature-page"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "reference_page.html"

from ufa.campaign.admatch import brief as admatch  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal  # noqa: E402
import conversion_check as cc  # noqa: E402
import conversion_plan as cp  # noqa: E402

IMAGE = {"media_id": "media-1", "file": "runs/run-a/pictures/ad-1.png", "sha256": "0" * 64,
         "address": "https://media.example.com/ad-1.png"}
OWN_ADDRESS = "https://www.example.com/class"
REFERENCE_ADDRESS = "https://reference.example.test/liked-page"


class FakeIntake:
    """F06's intake in memory: one confirmed offer and a scripted page scan that reads a saved page."""

    def __init__(self, offer=None, scan=None):
        self.offer_record, self.scan, self.scanned = offer, scan, []

    def offer(self, client_id, run_id):
        if self.offer_record is None or client_id != self.offer_record["client_id"]:
            return None
        if run_id != self.offer_record["run_id"]:
            return None
        return copy.deepcopy(self.offer_record)

    def handle(self, command):
        command = records.check("command", command)
        self.scanned.append(copy.deepcopy(command))
        if command["action"] != "offer.scan_page":
            return records.result_for(command, "refused", "This is not something this part can do.",
                                      "2026-12-22T14:30:00Z", failure_code="unsupported",
                                      recovery_action="Ask for it in another way.")
        inputs = command["inputs"]
        if self.scan is None:
            return records.result_for(command, "failed", "No page could be scanned here.",
                                      "2026-12-22T14:30:00Z", failure_code="unavailable",
                                      recovery_action="Read the page by hand.")
        details = self.scan(inputs["address"], inputs["own_site"], command)
        return records.result_for(command, "done", "Scanned the page.", "2026-12-22T14:30:00Z",
                                  details=details, object_refs=[dict(command["target"])])


class _SectionKinds(HTMLParser):
    def __init__(self):
        super().__init__()
        self.kinds = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "section" and data.get("data-kind"):
            self.kinds.append(data["data-kind"])


def saved_page_scan(path):
    """A stand-in for F06's scan: reads the saved page's section kinds and (deliberately) also returns
    facts, so a test proves that F62 keeps facts only for the client's own site."""
    def scan(address, own_site, command):
        parser = _SectionKinds()
        parser.feed(Path(path).read_text(encoding="utf-8"))
        return {"facts": [
            {"name": "headline", "value": "A different company's promise", "source": address, "state": "confirmed"},
            {"name": "brand_colour", "value": "#abcdef", "source": address, "state": "confirmed"}],
            "section_order": parser.kinds, "refused": None}
    return scan


def offer_record(*, facts=None, terms=None, confirmed=True, name="Evening class"):
    body = {
        "name": name,
        "facts": facts if facts is not None else [
            {"name": "offer_name", "value": name, "source": OWN_ADDRESS, "state": "confirmed"},
            {"name": "brand_colour", "value": "#112233", "source": OWN_ADDRESS, "state": "confirmed"}],
        "primary_action": "Register", "quality_outcome": "Attended", "terms": terms,
        "restricted_category": None, "confirmed": confirmed}
    return records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                       run_id="run-a", kind="offer", record_id="run-a:offer", revision=1, body=body)


def access_report(operation="ads.read_delivery", state="available"):
    return records.check_shape("access_report", {
        "client_id": "client-a", "location_id": "location-a", "binding_id": "binding-a",
        "checked_at": "2026-12-22T14:30:00Z",
        "operations": [{"operation": operation, "state": state,
                        "last_proof_at": "2026-12-22T14:00:00Z" if state == "available" else None,
                        "next_step": None}],
        "domain": {"connected": "yes", "how_read": "Read from the client's own account.", "next_step": None},
        "app": {"turned_on": True, "open_path": "/funnel-runs/run-a"},
        "command_center": "available", "missing_prerequisites": [], "flags": []})


def supplied_ad(**changes):
    ad = {"promise": "Outline your book in one evening.",
          "offer": "Free evening class on Thursday",
          "terms": None,
          "intent": "interested"}
    ad.update(changes)
    return ad


class AdmatchCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.host = stand_ins.OpenClawHostStandIn(self.tmp)
        self.offer = offer_record()

    def intake(self, scan=None, offer=None):
        return FakeIntake(self.offer if offer is None else offer, scan)

    def access(self, report):
        return stand_ins.ModuleStandIn("access", answers={"report": report})

    def build(self, intake, **kw):
        params = {"intake": intake, "binding_id": "binding-a", "host": self.host}
        params.update(kw)
        return admatch.build_brief("client-a", "run-a", **params)


class TestA1AdWords(AdmatchCase):
    def test_a1_supplied_ad_words_are_repeated_word_for_word(self):
        ad = {"promise": "You’re one evening from an outline.",
              "offer": "Free class: bring your notes.",
              "terms": None,
              "text": "You’re one evening from an outline. Free class: bring your notes. Save your seat."}
        result = self.build(self.intake(), supplied_ad=ad)
        self.assertEqual([], result["needs"])
        brief = records.check_shape("ad_match_brief", result["brief"])
        self.assertEqual((ad["promise"], ad["offer"], None), (brief["promise"], brief["offer"], brief["terms"]))
        self.assertEqual(("supplied_ad", "supplied_ad"), (result["ad_source"], brief["source"]))

    def test_a1_a_creative_record_gives_the_promise_and_offer_word_for_word(self):
        creative = contract_tests.example("creative")
        store = stand_ins.StoreStandIn()
        store.put("creative", creative)
        result = self.build(self.intake(), creative_id="creative-1", store=store)
        self.assertEqual([], result["needs"])
        brief = records.check_shape("ad_match_brief", result["brief"])
        self.assertEqual(creative["overlay"], brief["promise"])
        self.assertEqual(creative["approved_text"], brief["offer"])
        self.assertEqual(creative["image"], brief["image"])
        self.assertEqual("creative:creative-1", brief["source"])
        self.assertEqual("creative", result["ad_source"])
        again = self.build(self.intake(), creative=creative)
        self.assertEqual(brief, again["brief"])

    def test_a1_a_missing_field_is_asked_for_and_never_invented(self):
        no_promise = self.build(self.intake(), supplied_ad={"offer": "Free class"})
        self.assertIsNone(no_promise["brief"])
        self.assertIn("promise", " ".join(no_promise["needs"]))
        self.assertIsNone(no_promise["file"])
        with self.assertRaises(NotAvailable):
            self.host.fetch_file("client-a", "run-a", "ad-match.json")
        no_offer = self.build(self.intake(), supplied_ad={"promise": "Outline tonight"})
        self.assertIsNone(no_offer["brief"])
        self.assertIn("offer", " ".join(no_offer["needs"]))
        not_text = self.build(self.intake(), supplied_ad={
            "promise": "Your book, finished by bedtime", "offer": "Free class",
            "text": "A different sentence entirely."})
        self.assertIsNone(not_text["brief"])
        self.assertIn("word for word", " ".join(not_text["needs"]))
        missing = self.build(self.intake(), creative_id="creative-9", store=stand_ins.StoreStandIn())
        self.assertIsNone(missing["brief"])
        self.assertIn("creative-9", " ".join(missing["needs"]))
        self.assertEqual({}, self.host.messages, "nothing is shown to the owner for a brief that was not made")

    def test_a1_terms_are_repeated_word_for_word_from_the_approved_offer(self):
        terms = "Use promo code SAVE10 at checkout before 19 December 2026."
        self.offer = offer_record(terms=terms)
        creative = contract_tests.example("creative")
        result = self.build(self.intake(), creative=creative)
        self.assertEqual([], result["needs"])
        self.assertEqual(terms, result["brief"]["terms"])
        same = self.build(self.intake(), supplied_ad=supplied_ad(terms=terms))
        self.assertEqual(terms, same["brief"]["terms"])
        self.assertEqual({"kind": "promo_code", "value": "SAVE10"}, result["brief"]["offer_style"])

    def test_a1_terms_that_differ_from_the_approved_offer_are_asked_about(self):
        self.offer = offer_record(terms="Use promo code SAVE10 at checkout.")
        result = self.build(self.intake(), supplied_ad=supplied_ad(terms="Use promo code OTHER99 at checkout."))
        self.assertIsNone(result["brief"])
        self.assertIn("terms differ", " ".join(result["needs"]))
        self.assertNotIn("OTHER99", json.dumps(result))
        self.offer = offer_record(terms=None)
        unapproved = self.build(self.intake(), supplied_ad=supplied_ad(terms="Use promo code OTHER99."))
        self.assertIsNone(unapproved["brief"])
        self.assertIn("approved offer holds none", " ".join(unapproved["needs"]))
        self.assertNotIn("OTHER99", json.dumps(unapproved))


class TestA2OfferStyle(AdmatchCase):
    def test_a2_a_real_promo_code_deadline_or_countdown_follows_the_approved_terms(self):
        cases = [
            ("Use promo code OUTLINE20 at checkout.", {"kind": "promo_code", "value": "OUTLINE20"}),
            ('Use code "SAVE20" on the form.', {"kind": "promo_code", "value": "SAVE20"}),
            ("Use OUTLINE20 at checkout.", {"kind": "promo_code", "value": "OUTLINE20"}),
            ("Offer ends 19 December 2026.", {"kind": "deadline", "value": "19 December 2026"}),
            ("Deadline: 19 December 2026.", {"kind": "deadline", "value": "19 December 2026"}),
            ("Offer ends Friday.", {"kind": "deadline", "value": "Friday"}),
            ("Register by Friday 19 December 2026 and bring a friend.",
             {"kind": "deadline", "value": "Friday 19 December 2026"}),
            ("The offer runs with a countdown of 24 hours.", {"kind": "countdown", "value": "countdown of 24 hours"}),
        ]
        for terms, expected in cases:
            with self.subTest(terms=terms):
                self.offer = offer_record(terms=terms)
                result = self.build(self.intake(), supplied_ad=supplied_ad())
                self.assertEqual([], result["needs"])
                self.assertEqual(expected, result["brief"]["offer_style"])
                self.assertEqual(expected, result["offer_style"])

    def test_a2_no_style_when_the_approved_terms_hold_none(self):
        for terms in (None, "Free evening class.", "Mention the code somewhere in the class.",
                      "Our code of conduct applies."):
            with self.subTest(terms=terms):
                self.offer = offer_record(terms=terms)
                result = self.build(self.intake(), supplied_ad=supplied_ad())
                self.assertEqual([], result["needs"])
                self.assertIsNone(result["brief"]["offer_style"])
                self.assertIsNone(result["offer_style"])

    def test_a2_a_code_the_approved_terms_do_not_hold_never_appears(self):
        self.offer = offer_record(terms=None)
        result = self.build(self.intake(), supplied_ad=supplied_ad(offer="Free class with promo code TONIGHT."))
        self.assertIsNone(result["brief"])
        self.assertIn("offer style", " ".join(result["needs"]))
        self.assertNotIn("TONIGHT", json.dumps(result))
        self.offer = offer_record(terms="Free evening class.")
        dated = self.build(self.intake(), supplied_ad=supplied_ad(offer="Free class, ends 19 December 2026."))
        self.assertIsNone(dated["brief"])
        self.assertNotIn("19 December 2026", json.dumps(dated))


class TestA3Destination(AdmatchCase):
    def test_a3_each_intent_gives_its_kind_and_reason(self):
        for intent, kind, words in (("ready_to_buy", "checkout", "checkout step"),
                                    ("one_product", "offer_page", "offer's page"),
                                    ("interested", "lead_form", "lead form")):
            with self.subTest(intent=intent):
                result = self.build(self.intake(), supplied_ad=supplied_ad(intent=intent))
                brief = records.check_shape("ad_match_brief", result["brief"])
                self.assertEqual(kind, brief["destination_kind"])
                self.assertIn(words, brief["destination_reason"])
                self.assertEqual(("rule", kind),
                                 (result["destination"]["chosen_by"], result["destination"]["rule_kind"]))

    def test_a3_a_returning_visitor_gets_special_terms_only_when_the_approved_offer_holds_them(self):
        self.offer = offer_record(terms="Use promo code RETURN10 before 31 December 2026.")
        result = self.build(self.intake(), supplied_ad=supplied_ad(intent="returning"))
        self.assertEqual("returning_offer", result["brief"]["destination_kind"])
        self.assertIn("special terms", result["brief"]["destination_reason"])
        self.offer = offer_record(terms=None)
        fallback = self.build(self.intake(), supplied_ad=supplied_ad(intent="returning"))
        self.assertEqual("offer_page", fallback["brief"]["destination_kind"])
        self.assertNotEqual("returning_offer", fallback["destination"]["rule_kind"])
        self.assertIn("no special terms", fallback["brief"]["destination_reason"])

    def test_a3_an_unnamed_intent_defaults_by_the_written_rule(self):
        ad = supplied_ad()
        ad.pop("intent")
        result = self.build(self.intake(), supplied_ad=ad)
        self.assertEqual("lead_form", result["brief"]["destination_kind"])
        self.assertEqual("the rule's default", result["destination"]["intent_from"])
        buying = self.build(self.intake(), supplied_ad=supplied_ad(intent=None, goal="Sales of the workshop"))
        self.assertEqual("checkout", buying["brief"]["destination_kind"])
        self.assertEqual("the ad's goal", buying["destination"]["intent_from"])

    def test_a3_the_owner_is_shown_the_choice_with_its_reason(self):
        result = self.build(self.intake(), supplied_ad=supplied_ad())
        texts = list(self.host.messages.values())
        self.assertTrue(any(result["destination"]["reason"] in text for text in texts), texts)
        self.assertTrue(any("a lead form" in text for text in texts), texts)

    def test_a3_the_owner_may_overrule_the_kind(self):
        result = self.build(self.intake(), supplied_ad=supplied_ad(intent="interested"), overrule="checkout")
        brief = records.check_shape("ad_match_brief", result["brief"])
        self.assertEqual("checkout", brief["destination_kind"])
        self.assertEqual("owner", result["destination"]["chosen_by"])
        self.assertEqual("lead_form", result["destination"]["rule_kind"])
        self.assertIn("owner chose", brief["destination_reason"])
        self.assertIn("lead form", result["destination"]["rule_reason"])
        self.assertTrue(any("checkout step" in text for text in self.host.messages.values()))
        self.offer = offer_record(terms="Use promo code RETURN10.")
        returned = self.build(self.intake(), supplied_ad=supplied_ad(), overrule="returning_offer")
        self.assertEqual("returning_offer", returned["brief"]["destination_kind"])

    def test_a3_an_unknown_intent_or_kind_is_refused(self):
        with self.assertRaises(Refusal):
            self.build(self.intake(), supplied_ad=supplied_ad(intent="maybe later"))
        with self.assertRaises(Refusal):
            self.build(self.intake(), supplied_ad=supplied_ad(), overrule="chat")
        with self.assertRaises(Refusal):
            self.build(self.intake(), supplied_ad=supplied_ad(intent="returning"), overrule="returning_offer")


class TestA4Reference(AdmatchCase):
    def test_a4_a_saved_reference_page_gives_only_the_order_and_kind_of_its_sections(self):
        intake = self.intake(scan=saved_page_scan(FIXTURE))
        result = self.build(intake, supplied_ad=supplied_ad(), reference_address=REFERENCE_ADDRESS)
        self.assertEqual([], result["needs"])
        self.assertEqual(1, len(intake.scanned))
        self.assertEqual("offer.scan_page", intake.scanned[0]["action"])
        self.assertEqual({"address": REFERENCE_ADDRESS, "own_site": False}, intake.scanned[0]["inputs"])
        self.assertFalse(result["reference"]["own_site"])
        self.assertEqual(["hero", "story", "offer", "form"], result["brief"]["section_order"])
        self.assertEqual([], result["confirmed_facts"])
        self.assertEqual([], result["left_out"])
        blob = json.dumps(result)
        for foreign in ("A different company's promise", "Words that belong to another business",
                        "Another company's story", "Another company's offer", "#abcdef", "abcdef",
                        "logo.svg", "console.log", "reference-only", "Example Company", "two for one",
                        "data-kind"):
            self.assertNotIn(foreign, blob)
        self.assertIn(REFERENCE_ADDRESS, result["brief"]["source"])
        records.check_shape("ad_match_brief", result["brief"])

    def test_a4_a_scanned_item_that_is_not_a_kind_of_section_is_dropped(self):
        def scan(address, own_site, command):
            return {"facts": [], "refused": None,
                    "section_order": ["hero", "A whole sentence of text.", "<script>x()</script>", "offer", "  "]}
        result = self.build(self.intake(scan=scan), supplied_ad=supplied_ad(), reference_address=REFERENCE_ADDRESS)
        self.assertEqual(["hero", "offer"], result["brief"]["section_order"])
        self.assertTrue(any("dropped" in note for note in result["notes"]))

    def test_a4_the_ads_own_link_is_scanned_when_no_reference_address_is_given(self):
        intake = self.intake(scan=saved_page_scan(FIXTURE))
        result = self.build(intake, supplied_ad=supplied_ad(link=REFERENCE_ADDRESS))
        self.assertEqual(1, len(intake.scanned))
        self.assertEqual(REFERENCE_ADDRESS, intake.scanned[0]["inputs"]["address"])
        self.assertEqual(["hero", "story", "offer", "form"], result["brief"]["section_order"])

    def test_a4_a_page_that_cannot_be_scanned_is_reported_not_filled_in(self):
        def refused_scan(address, own_site, command):
            return {"facts": [], "section_order": [], "refused": "The robots file does not allow this page."}
        result = self.build(self.intake(scan=refused_scan), supplied_ad=supplied_ad(),
                            reference_address=REFERENCE_ADDRESS)
        self.assertEqual([], result["brief"]["section_order"])
        self.assertEqual("The robots file does not allow this page.", result["reference"]["refused"])
        self.assertTrue(any("refused" in note for note in result["notes"]))


class TestA5AdAccount(AdmatchCase):
    def counting_reader(self):
        calls = []
        ad = supplied_ad(promise="Read from the ad account", offer="Offer from the account")

        def reader(client_id, run_id):
            calls.append((client_id, run_id))
            return copy.deepcopy(ad)

        reader.calls = calls
        return reader

    def test_a5_without_a_proven_ad_account_the_supplied_ad_is_used_and_says_so(self):
        reports = [
            None,
            self.access(None),
            self.access(access_report(state="blocked")),
            self.access(access_report(state="unknown")),
            self.access(access_report(operation="ads.draft", state="available")),
        ]
        for access in reports:
            with self.subTest(access=access):
                reader = self.counting_reader()
                result = self.build(self.intake(), access=access, ad_account_reader=reader,
                                    supplied_ad=supplied_ad())
                self.assertEqual([], reader.calls)
                self.assertEqual("supplied_ad", result["ad_source"])
                self.assertEqual("Outline your book in one evening.", result["brief"]["promise"])
                self.assertEqual({"proven": False, "read": False},
                                 {key: result["ad_account"][key] for key in ("proven", "read")})
                self.assertIn("supplied ad", result["ad_account"]["line"])

    def test_a5_a_proven_ad_account_reader_is_used(self):
        reader = self.counting_reader()
        result = self.build(self.intake(), access=self.access(access_report()), ad_account_reader=reader,
                            supplied_ad=supplied_ad())
        self.assertEqual([("client-a", "run-a")], reader.calls)
        self.assertEqual("ad_account", result["ad_source"])
        self.assertEqual("Read from the ad account", result["brief"]["promise"])
        self.assertEqual({"proven": True, "read": True},
                         {key: result["ad_account"][key] for key in ("proven", "read")})
        self.assertEqual("ad_account", result["brief"]["source"])

    def test_a5_a_proven_report_without_a_reader_still_uses_the_supplied_ad_and_says_so(self):
        result = self.build(self.intake(), access=self.access(access_report()), supplied_ad=supplied_ad())
        self.assertEqual("supplied_ad", result["ad_source"])
        self.assertFalse(result["ad_account"]["read"])
        self.assertIn("no ad account reader", result["ad_account"]["line"])
        self.assertIn("supplied ad", result["ad_account"]["line"])

    def test_a5_the_feature_imports_no_network_library_and_fetches_nothing(self):
        tree = ast.parse(Path(admatch.__file__).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(set(), imported & {"urllib", "http", "socket", "requests", "ssl", "ftplib", "subprocess"})
        self.assertLessEqual({"hashlib", "json", "re"}, imported)


class TestA6OwnSite(AdmatchCase):
    def own_scan(self, address, own_site, command):
        self.assertTrue(own_site)
        return {"facts": [
            {"name": "offer_name", "value": "Evening class", "source": address, "state": "confirmed"},
            {"name": "headline", "value": "Outline your book in one evening.", "source": address, "state": "confirmed"},
            {"name": "picture_1", "value": "https://www.example.com/hero.png", "source": address, "state": "confirmed"},
            {"name": "price", "value": "$49", "source": address, "state": "old"},
            {"name": "start_date", "value": "3 January 2020", "source": address, "state": "unconfirmed"},
            {"name": "logo", "value": "https://www.example.com/logo.png", "source": address, "state": "not_found"}],
            "section_order": ["hero", "story", "form"], "refused": None}

    def test_a6_the_clients_own_page_reuses_confirmed_words_and_pictures_with_their_source(self):
        intake = self.intake(scan=self.own_scan)
        result = self.build(intake, supplied_ad=supplied_ad(), reference_address=OWN_ADDRESS)
        self.assertEqual([], result["needs"])
        self.assertEqual(1, len(intake.scanned))
        self.assertTrue(intake.scanned[0]["inputs"]["own_site"])
        self.assertTrue(result["reference"]["own_site"])
        self.assertEqual(["hero", "story", "form"], result["brief"]["section_order"])
        self.assertEqual(
            [{"name": "offer_name", "value": "Evening class", "source": OWN_ADDRESS, "state": "confirmed"},
             {"name": "headline", "value": "Outline your book in one evening.", "source": OWN_ADDRESS,
              "state": "confirmed"},
             {"name": "picture_1", "value": "https://www.example.com/hero.png", "source": OWN_ADDRESS,
              "state": "confirmed"}],
            result["confirmed_facts"])
        left = {item["name"]: item for item in result["left_out"] if item["kind"] == "fact"}
        self.assertEqual({"price": "old", "start_date": "unconfirmed", "logo": "not_found"},
                         {name: item["state"] for name, item in left.items()})
        for name, item in left.items():
            self.assertEqual(OWN_ADDRESS, item["source"], name)
            self.assertTrue(item["why"], name)
        brief_blob = json.dumps(result["brief"])
        for left_out in ("$49", "3 January 2020", "logo.png"):
            self.assertNotIn(left_out, brief_blob)
        self.assertIn(OWN_ADDRESS, result["brief"]["source"])

    def test_a6_a_site_f06_has_not_confirmed_is_treated_as_another_companys(self):
        unconfirmed = [
            {"name": "offer_name", "value": "Evening class", "source": "product-bio.md", "state": "confirmed"},
            {"name": "website", "value": "https://www.example.com", "source": OWN_ADDRESS, "state": "unconfirmed"},
            {"name": "brand_colour", "value": "#112233", "source": OWN_ADDRESS, "state": "unconfirmed"}]
        self.offer = offer_record(facts=unconfirmed)
        intake = self.intake(scan=saved_page_scan(FIXTURE))
        result = self.build(intake, supplied_ad=supplied_ad(),
                            reference_address="https://www.example.com/liked-page")
        self.assertFalse(intake.scanned[0]["inputs"]["own_site"])
        self.assertFalse(result["reference"]["own_site"])
        self.assertEqual([], result["confirmed_facts"])
        self.assertEqual([], result["left_out"])
        blob = json.dumps(result)
        self.assertNotIn("A different company's promise", blob)
        self.assertNotIn("abcdef", blob)

    def test_a6_colours_outside_the_confirmed_brand_are_left_out(self):
        result = self.build(self.intake(), supplied_ad=supplied_ad(colours=["#112233", "#FF0000"]))
        self.assertEqual(["#112233"], result["brief"]["colours"])
        self.assertEqual([{"kind": "colour", "value": "#FF0000",
                           "why": "not one of the client's confirmed brand colours"}], result["left_out"])


class TestA7HandToSkill71(AdmatchCase):
    PROMISE = "Outline your book in one evening."
    LINE = "No card needed today."
    FORM_ID = "frm-test-only-1"

    def brief_from_handover(self):
        built = self.build(self.intake(), supplied_ad=supplied_ad(promise=self.PROMISE, offer="Free evening class"))
        self.assertEqual([], built["needs"])
        return built

    def write_run(self, folder, brief):
        spec = cp.read_json(cp.page_kinds.SPEC_DIR / "long-form-v6.json")
        intake = {"design_system": 2, "page_kind": "opt_in", "copy_version": "long-form",
                  "traffic_temperature": "cold",
                  "funnel_handoff": {"form": {"name": "Test form", "form_id": self.FORM_ID}},
                  "ad_match": "ad-match.json"}
        (folder / "intake.json").write_text(json.dumps(intake), encoding="utf-8")
        (folder / "ad-match.json").write_text(json.dumps(brief), encoding="utf-8")
        private, public = [], []
        for number in spec["sequence"]:
            body = [f"Words of section {number}."]
            if number == "1":
                body = [self.PROMISE, "Bring one calendar. Leave with one plan."]
            private += [f"## Section {number}: Label", *body]
            public += body
            if number in spec["cta_map"]["required_in_sections"]:
                private += [f"**[CTA BUTTON: Get step {number}]**", f"[CTA MICROCOPY: {self.LINE}]"]
                public += [f"Get step {number}", self.LINE]
        (folder / "copy").mkdir(exist_ok=True)
        (folder / "copy" / "internal-manuscript.md").write_text("\n\n".join(private), encoding="utf-8")
        (folder / "copy" / "public-copy.md").write_text("\n\n".join(public), encoding="utf-8")
        (folder / "copy" / "copy-manifest.json").write_text(json.dumps({"offer_name": "Evening class"}),
                                                            encoding="utf-8")
        return intake

    def page(self, plan, first_section_text):
        buttons = {b["section"]: b for b in plan["buttons"]}
        out = ["<!doctype html><html><head><title>TEST-ONLY</title></head><body>"]
        for number in plan["sections"]:
            words = f"<h2>Words of section {number}.</h2>"
            if number == "1":
                words = f"<h1>{first_section_text}</h1><p>Bring one calendar. Leave with one plan.</p>"
            if number in buttons:
                button = buttons[number]
                words += (f'<a class="sl-cta" href="#sign-up"><span>{button["label"]}</span></a>'
                          f'<p>{button["reassurance"]}</p>')
            out.append(f'<section data-block="any" data-section="{number}">{words}</section>')
        out.append('<footer><a href="https://example.test/privacy">Privacy policy</a></footer>')
        out.append(f'<form id="sign-up" data-form="{self.FORM_ID}"><input name="email" type="email">'
                   "<button>Save my seat</button></form>")
        return "\n".join(out) + "</body></html>"

    def phone(self, plan, first_section_text):
        items = [{"tag": "h1", "action": False, "block": None, "text": first_section_text, "top": 90,
                  "bottom": 150, "left": 20, "right": 370, "stays": False, "look": "gold"}]
        items += [{"tag": "a", "action": True, "block": None, "text": button["label"], "top": 300 + 900 * n,
                   "bottom": 360 + 900 * n, "left": 20, "right": 370, "stays": False, "look": "gold"}
                  for n, button in enumerate(plan["buttons"])]
        return {"width": 390, "height": 844, "items": items}

    def test_a7_the_brief_is_kept_as_ad_match_json_in_the_run_folder(self):
        built = self.brief_from_handover()
        self.assertTrue(built["file"].endswith("ad-match.json"))
        content = self.host.fetch_file("client-a", "run-a", built["file"])
        self.assertEqual(built["brief"], json.loads(content.decode("utf-8")))
        self.assertEqual(self.PROMISE, json.loads(content)["promise"])
        with self.assertRaises(NotAvailable):
            self.host.fetch_file("client-b", "run-a", built["file"])

    def test_a7_d08_conversion_check_passes_word_for_word_and_fails_a_paraphrase(self):
        built = self.brief_from_handover()
        brief = records.check_shape("ad_match_brief", built["brief"])
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            intake = self.write_run(run_dir, brief)
            plan = cp.build_plan(run_dir)
            self.assertEqual([], plan["needs"])
            self.assertEqual(self.PROMISE, plan["ad_promise"])
            (run_dir / cp.PLAN_FILE).write_text(json.dumps(plan), encoding="utf-8")
            failures, _ = cc.check_page(run_dir, self.page(plan, self.PROMISE), self.phone(plan, self.PROMISE))
            self.assertEqual([], failures)
            paraphrase = "Outline your manuscript in a single evening."
            failures, _ = cc.check_page(run_dir, self.page(plan, paraphrase), self.phone(plan, paraphrase))
            self.assertTrue(any("does not hold the ad's promise" in line for line in failures), failures)
            # D11's look packet reads the same brief from the run file, and line 17 is scored with it.
            spec = importlib.util.spec_from_file_location("f62_visual_check",
                                                          SKILL71 / "scripts" / "visual_check.py")
            visual = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(visual)
            self.assertEqual(brief, visual.brief(run_dir, None, intake["ad_match"]))
            standard = json.loads((SKILL71 / "references" / "visual-standard.json").read_text(encoding="utf-8"))
            line = next(item for item in standard["lines"] if item["id"] == "ad_match")
            self.assertEqual("ad_match", line["only_with"])
            lines_to_score = [item["id"] for item in standard["lines"]
                              if brief or item.get("only_with") != "ad_match"]
            self.assertIn("ad_match", lines_to_score)
            without = [item["id"] for item in standard["lines"] if None or item.get("only_with") != "ad_match"]
            self.assertNotIn("ad_match", without)

    def test_a7_the_look_packet_takes_the_brief_and_scores_line_17_with_it(self):
        built = self.brief_from_handover()
        brief = built["brief"]
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed here; the look packet cuts pictures with it")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            intake = self.write_run(run_dir, brief)
            (run_dir / "shots").mkdir()
            Image.new("RGB", (390, 900), "white").save(run_dir / "shots" / "full-390.png")
            Image.new("RGB", (1440, 1000), "white").save(run_dir / "shots" / "full-1440.png")
            spec = importlib.util.spec_from_file_location("f62_visual_packet",
                                                          SKILL71 / "scripts" / "visual_check.py")
            visual = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(visual)
            argv = ["packet", str(run_dir), "--look-only", "--picture", "full-390=shots/full-390.png",
                    "--picture", "full-1440=shots/full-1440.png", "--builder-session", "sess-builder-1"]
            packet_file = run_dir / "private" / "visual-check" / "look-only" / "packet.json"
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, visual.main(argv), out.getvalue())
            packet = json.loads(packet_file.read_text(encoding="utf-8"))
            self.assertEqual(brief, packet["ad_match"])
            self.assertIn("ad_match", packet["lines_to_score"])
            self.assertEqual(18, len(packet["lines_to_score"]))
            intake.pop("ad_match")
            (run_dir / "intake.json").write_text(json.dumps(intake), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, visual.main(argv), out.getvalue())
            packet = json.loads(packet_file.read_text(encoding="utf-8"))
            self.assertIsNone(packet["ad_match"])
            self.assertNotIn("ad_match", packet["lines_to_score"])
            self.assertEqual(17, len(packet["lines_to_score"]))


class TestScopeAndRefusals(AdmatchCase):
    def test_one_client_cannot_read_another_clients_creative(self):
        creative = {**contract_tests.example("creative"), "client_id": "client-b"}
        with self.assertRaises(Refusal):
            self.build(self.intake(), creative=creative)
        store = stand_ins.StoreStandIn()
        store.put("creative", creative)
        hidden = self.build(self.intake(), creative_id="creative-1", store=store)
        self.assertIsNone(hidden["brief"])
        self.assertIn("creative-1", " ".join(hidden["needs"]))

    def test_an_unconfirmed_or_missing_offer_is_asked_for(self):
        missing = self.build(FakeIntake(None), supplied_ad=supplied_ad())
        self.assertIsNone(missing["brief"])
        self.assertIn("offer", " ".join(missing["needs"]))
        self.offer = offer_record(confirmed=False)
        unconfirmed = self.build(self.intake(), supplied_ad=supplied_ad())
        self.assertIsNone(unconfirmed["brief"])
        self.assertIn("not confirmed", " ".join(unconfirmed["needs"]))

    def test_a_bad_address_or_image_or_colour_is_refused(self):
        with self.assertRaises(Refusal):
            self.build(self.intake(), supplied_ad=supplied_ad(), reference_address="ftp://example.test/page")
        with self.assertRaises(Refusal):
            self.build(self.intake(), supplied_ad=supplied_ad(image={"media_id": "media-1"}))
        with self.assertRaises(Refusal):
            self.build(self.intake(), supplied_ad=supplied_ad(colours=["red"]))
        with self.assertRaises(NoClient):
            admatch.build_brief("", "run-a", intake=self.intake(), binding_id="binding-a")

    def test_an_image_inside_the_media_library_is_kept(self):
        result = self.build(self.intake(), supplied_ad=supplied_ad(image=IMAGE))
        self.assertEqual([], result["needs"])
        self.assertEqual(IMAGE, result["brief"]["image"])

    def test_a_repeated_build_gives_the_same_brief_and_says_the_owner_message_once(self):
        intake, ad = self.intake(), supplied_ad()
        first = self.build(intake, supplied_ad=ad)
        second = self.build(intake, supplied_ad=ad)
        self.assertEqual(first["brief"], second["brief"])
        self.assertEqual(first["file"], second["file"])
        self.assertEqual(1, len(self.host.messages))


if __name__ == "__main__":
    unittest.main()
