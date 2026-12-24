"""F18 Google Search campaigns: no Meta format constraints (F18-A1), and a separate keyword
fallback, disabled unsupported actions and no unapproved live rewrite (F18-A2)."""
import copy
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal  # noqa: E402
from ufa.adapters.plai.search import (  # noqa: E402
    DEFAULT_TRACKING_LABELS,
    GOOGLE_PLACE,
    GOOGLE_SEARCH_LIMITS,
    LIVE_REWRITE_ACTION,
    META_ONLY_FIELDS,
    SUPPORTED_PROVIDER_ACTIONS,
    UNSUPPORTED_PROVIDER_ACTIONS,
    SearchRefusal,
    action_statuses,
    apply_live_rewrite,
    build_campaign,
    build_final_url,
    check_descriptions,
    check_headlines,
    check_keywords,
    check_locations,
    check_objective,
    check_paths,
    check_tracking_labels,
    disabled_actions,
    handoff,
    resolve_keyword,
    review_only_export,
    route_request,
    tracking_labels,
    validate_google_search,
    validate_plan,
)
from ufa.adapters.plai.search import campaign as campaign_module  # noqa: E402
from ufa.adapters.plai.search import handoff as handoff_module  # noqa: E402
from ufa.adapters.plai.search import limits as limits_module  # noqa: E402

NOW = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)
BUDGET = {"amount_minor": 5000, "currency": "USD"}
LINKS = [
    {"page_key": "main", "audience_tag": None, "place": "google_search", "address": "https://www.example.com/class"},
    {"page_key": "solo", "audience_tag": "solo", "place": "google_search",
     "address": "https://www.example.com/solo?aud=solo"},
    {"page_key": "creators", "audience_tag": "creators", "place": "google_search",
     "address": "https://www.example.com/creators?aud=creators"},
]
HEADLINES = ["Outline your book tonight", "Plan three chapters", "Free evening class"]
DESCRIPTIONS = [
    "Bring your book idea to Thursday's free class and outline it in one evening.",
    "Save your seat for the free class and leave with a clear outline for your book.",
]
PATHS = ["class", "outline"]


def destination_fixture():
    destination = copy.deepcopy(tables.examples()["contracts"]["destination"])
    for page in destination["pages"]:
        if page["page_key"] == "creators":
            page["state"] = "published"
            page["address"] = "https://www.example.com/creators"
    return destination


def base_spec():
    return {
        "destination": destination_fixture(),
        "links": copy.deepcopy(LINKS),
        "objective": "search_leads",
        "locations": ["geoTargetConstants/2840", "geoTargetConstants/21137"],
        "ad": {"headlines": list(HEADLINES), "descriptions": list(DESCRIPTIONS), "paths": list(PATHS)},
        "intent_groups": [
            {"intent": "outline", "page_key": "solo",
             "keywords": [{"text": "book", "match": "broad"}, {"text": "book outline", "match": "phrase"}],
             "negative_keywords": [{"text": "free template", "match": "phrase"}]},
            {"intent": "class", "page_key": "creators",
             "keywords": [{"text": "book class", "match": "phrase"}], "negative_keywords": []},
            {"intent": "outline_class", "page_key": "solo",
             "keywords": [{"text": "book outline class", "match": "exact"}], "negative_keywords": []},
        ],
        "keyword_fallback": {"keywords": [{"text": "class coach", "match": "broad"}],
                             "negative_keywords": [{"text": "jobs", "match": "broad"}]},
    }


def binding_fixture(**changes):
    binding = copy.deepcopy(tables.examples()["contracts"]["binding"])
    binding.update(channel="google_search", ad_account_id="ad-account-1", ad_workspace_id="ad-workspace-1",
                   permitted_operations=["ads.draft", "ads.launch", "ads.read_delivery"])
    binding.update(changes)
    return binding


def report_fixture(**changes):
    report = copy.deepcopy(tables.examples()["shapes"]["access_report"])
    report["operations"] = [
        {"operation": action, "state": "available", "last_proof_at": "2026-12-22T14:30:00Z", "next_step": None}
        for action in SUPPORTED_PROVIDER_ACTIONS
    ]
    report.update(changes)
    return report


READING = {"platform_status": "live", "reading": {
    "read_at": "2026-12-22T14:30:00Z", "total": 42, "spend": None, "ids": [], "given_by_owner": False}}


class FakeTransport:
    """Stands in for F16's PLAi connection: its method names and its answers. Records, never sends."""

    def __init__(self, available=("ads.draft", "ads.launch", "ads.read_delivery", "ads.live_rewrite")):
        self.available = set(available)
        self.capabilities, self.methods, self.calls = [], [], []

    def _record(self, method, request, answer):
        self.methods.append(method)
        self.calls.append(copy.deepcopy(dict(request)))
        return copy.deepcopy(answer)

    def proven_for(self, action):
        self.capabilities.append(action)
        return action in self.available

    def save_draft(self, request):
        return self._record("save_draft", request, {"saved": True, "draft_ref": "draft-1"})

    def read_delivery(self, request):
        return self._record("read_delivery", request, READING)

    def _launch_call(self, request):
        return self._record("launch", request, {"platform_status": "submitted", "provider_ref": "campaign-1"})

    launch = _launch_call  # as in tests/F16/fixtures.py: a def named launch trips the bare launch() guard


def authority_fixture(*, status="approved", kind="paid_launch", action="ads.launch", amount=BUDGET,
                      expires="2027-01-01T00:00:00Z"):
    clock = stand_ins.Clock(NOW)
    approvals = stand_ins.ApprovalsStandIn(now=clock)
    obj = {"kind": "ad_set", "id": "ads-1", "revision": 1}
    approvals.plant({
        "approval_id": "approval-1", "client_id": "client-a", "location_id": "location-a", "run_id": "run-a",
        "request": {"kind": kind, "action": action, "object": obj, "plan": "Launch the Google Search campaign.",
                    "audience": "Solo owners", "amount": amount, "expires_at": expires,
                    "undo": "Pause the Google Search campaign."},
        "status": "pending", "decided_by": None, "decided_at": None, "decided_in": None,
    })
    if status == "approved":
        approvals.owner_decides("client-a", "approval-1", "approved")
    command = contract_tests.command("ads.launch", approval_refs=["approval-1"])
    authority = stand_ins.AuthorityStandIn(approvals, now=clock)
    return clock, approvals, authority, command, obj


class F18Test(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, call, *parts):
        with self.assertRaises(SearchRefusal) as caught:
            call()
        for part in parts:
            self.assertIn(part, str(caught.exception))
        return caught.exception

    def ad(self, **changes):
        ad = {"headlines": list(HEADLINES), "descriptions": list(DESCRIPTIONS), "paths": list(PATHS)}
        ad.update(changes)
        return ad

    def plan(self):
        return build_campaign(base_spec())


class TestGoogleSearchLimits(F18Test):
    """F18-A1: Google Search's own limits; no Meta format constraint is reused."""

    def test_limits_are_googles_and_not_metas(self):
        self.assertEqual(15, GOOGLE_SEARCH_LIMITS["max_headlines"])
        self.assertEqual(30, GOOGLE_SEARCH_LIMITS["headline_chars"])
        self.assertEqual(4, GOOGLE_SEARCH_LIMITS["max_descriptions"])
        self.assertEqual(90, GOOGLE_SEARCH_LIMITS["description_chars"])
        self.assertEqual(3, GOOGLE_SEARCH_LIMITS["min_headlines"])
        self.assertEqual(2, GOOGLE_SEARCH_LIMITS["min_descriptions"])
        self.assertEqual(2, GOOGLE_SEARCH_LIMITS["max_paths"])
        self.assertEqual(15, GOOGLE_SEARCH_LIMITS["path_chars"])
        self.assertEqual(80, GOOGLE_SEARCH_LIMITS["keyword_chars"])
        self.assertEqual(10, GOOGLE_SEARCH_LIMITS["keyword_words"])
        # A headine of 40 characters fits Meta's headline limit but not Search's 30.
        self.assertEqual(3, len(check_headlines(["A" * 30, "B", "C"])))
        self.assert_refused(lambda: check_headlines(["A" * 40, "B", "C"]), "40 characters", "allows 30")
        self.assert_refused(lambda: check_headlines(["A" * 31, "B", "C"]), "allows 30")
        # A description of 90 characters is valid; 91 is refused (Meta's 125-character hook is irrelevant).
        self.assertEqual(2, len(check_descriptions(["D" * 90, "Second line"])))
        self.assert_refused(lambda: check_descriptions(["D" * 91, "Second line"]), "allows 90")

    def test_headline_and_description_counts_and_paths(self):
        fifteen = [f"Offer line {chr(65 + i)}" for i in range(15)]
        self.assertEqual(15, len(check_headlines(fifteen)))
        self.assert_refused(lambda: check_headlines(fifteen + ["One too many"]), "15 headlines, not 16")
        self.assertEqual(3, len(check_headlines(["One", "Two", "Three"])))
        self.assert_refused(lambda: check_headlines(["One", "Two"]), "3 to 15 headlines, not 2")
        four = [f"Reason line {chr(65 + i)}" for i in range(4)]
        self.assertEqual(4, len(check_descriptions(four)))
        self.assert_refused(lambda: check_descriptions(four + ["One too many"]), "4 descriptions, not 5")
        self.assertEqual(2, len(check_descriptions(["One", "Two"])))
        self.assert_refused(lambda: check_descriptions(["Only one"]), "2 to 4 descriptions, not 1")
        self.assertEqual(["a" * 15, "b" * 15], check_paths(["a" * 15, "b" * 15]))
        self.assert_refused(lambda: check_paths(["a" * 16]), "allows 15")
        self.assert_refused(lambda: check_paths(["a", "b", "c"]), "at most 2 display paths")
        self.assert_refused(lambda: check_paths(["a/b"]), "plain path part")

    def test_empty_lines_and_placeholders_are_refused(self):
        self.assert_refused(lambda: check_headlines(["", "Two", "Three"]), "headline 1 is empty")
        self.assert_refused(lambda: check_descriptions(["Description 1", "Second"]), "placeholder")
        self.assert_refused(lambda: check_headlines(["Line one\nLine two", "B", "C"]), "one line")

    def test_meta_only_fields_are_refused_not_validated_as_search(self):
        for field, value in (("primary_text", "Bring your book idea to the class."), ("overlay", "Outline it"),
                             ("image", "runs/run-a/pictures/ad-1.png"), ("placements", ["facebook_feed"]),
                             ("call_to_action", "Sign up")):
            ad = self.ad(**{field: value})
            exc = self.assert_refused(lambda ad=ad: validate_google_search(ad), field, "Meta field")
            self.assertTrue(exc.problems)
        # A whole Meta Creative record is not a Google Search ad.
        meta_creative = tables.examples()["contracts"]["creative"]
        self.assert_refused(lambda: validate_google_search(meta_creative), "Meta field")
        # An unknown field is refused instead of silently ignored.
        self.assert_refused(lambda: validate_google_search(self.ad(alt_text="x")), "alt_text", "not a Google Search ad field")

    def test_no_meta_module_or_skill48_is_used(self):
        package = Path(campaign_module.__file__).parent
        for source in package.glob("*.py"):
            text = source.read_text(encoding="utf-8")
            for forbidden in ("48-facebook-ad-generator", "skill48", "ad_build_check", "build_plai_brief"):
                self.assertNotIn(forbidden, text, source.name)
        self.assertEqual("invalid_input", SearchRefusal.code)

    def test_the_adapter_makes_no_provider_call_of_its_own(self):
        package = Path(campaign_module.__file__).parent
        for source in package.glob("*.py"):
            text = source.read_text(encoding="utf-8")
            for forbidden in ("urllib.request", "http.client", "import requests", "import socket",
                              "import subprocess", "playwright", "selenium"):
                self.assertNotIn(forbidden, text, source.name)

    def test_google_search_ad_and_keywords_are_built_and_checked(self):
        checked = validate_google_search(self.ad(paths=None))
        self.assertEqual([], checked["paths"])
        good = check_keywords([{"text": "book outline", "match": "phrase"}, "book coach"])
        self.assertEqual([{"text": "book outline", "match": "phrase"}, {"text": "book coach", "match": "broad"}], good)
        self.assertEqual(1, len(check_keywords([{"text": "a" * 80, "match": "broad"}])))
        self.assert_refused(lambda: check_keywords([{"text": "a" * 81, "match": "broad"}]), "allows 80")
        self.assert_refused(lambda: check_keywords([{"text": " ".join(["kw"] * 11), "match": "broad"}]), "allows 10")
        self.assertEqual(10, len(check_keywords([{"text": " ".join(["kw"] * 10), "match": "broad"}])[0]["text"].split()))
        for bad, part in (([{"text": "book", "match": "loose"}], "match 'loose'"),
                          ([{"text": "-book", "match": "broad"}], "starts with '-'"),
                          ([{"text": "[book]", "match": "broad"}], "match-type punctuation"),
                          ([{"text": "book", "match": "broad"}, {"text": "book", "match": "broad"}], "repeats"),
                          ([{"text": "keyword 1", "match": "broad"}], "placeholder")):
            self.assert_refused(lambda bad=bad: check_keywords(bad), part)


class TestKeywordResolutionAndLinks(F18Test):
    """Building keyword/intent groups, the separate keyword fallback and matching final URLs."""

    def test_intent_groups_headlines_descriptions_negatives_and_urls_are_built(self):
        plan = self.plan()
        self.assertEqual(GOOGLE_PLACE, plan["channel"])
        self.assertEqual(["outline", "class", "outline_class"], [g["intent"] for g in plan["intent_groups"]])
        self.assertEqual(HEADLINES, plan["ad"]["headlines"])
        self.assertEqual(DESCRIPTIONS, plan["ad"]["descriptions"])
        self.assertEqual([{"text": "free template", "match": "phrase"}],
                         plan["intent_groups"][0]["negative_keywords"])
        solo_url = plan["intent_groups"][0]["final_url"]
        parsed = urlsplit(solo_url)
        query = parse_qs(parsed.query)
        self.assertEqual(("www.example.com", "/solo"), (parsed.hostname, parsed.path))
        self.assertEqual(["solo"], query["aud"])
        for key, value in DEFAULT_TRACKING_LABELS.items():
            self.assertEqual([value], query[key], key)
        main_url = plan["keyword_fallback"]["final_url"]
        main_query = parse_qs(urlsplit(main_url).query)
        self.assertEqual("www.example.com", urlsplit(main_url).hostname)
        self.assertNotIn("aud", main_query)
        self.assertEqual(["google"], main_query["utm_source"])
        self.assertEqual(["class coach"], [kw["text"] for kw in plan["keyword_fallback"]["keywords"]])
        self.assertNotIn(main_url, {group["final_url"] for group in plan["intent_groups"]})
        self.assertEqual(plan, validate_plan(plan))

    def test_exact_beats_phrase_beats_broad_and_matches_name_their_group(self):
        plan = self.plan()
        exact = resolve_keyword(plan, "book outline class")
        self.assertEqual(("outline_class", "keyword"), (exact["intent"], exact["source_precision"]))
        self.assertEqual({"text": "book outline class", "match": "exact"}, exact["matched"])
        phrase = resolve_keyword(plan, "book outline")
        self.assertEqual(("outline", "keyword"), (phrase["intent"], phrase["source_precision"]))
        self.assertEqual({"text": "book outline", "match": "phrase"}, phrase["matched"])
        class_click = resolve_keyword(plan, "book class")
        self.assertEqual(("class", "keyword"), (class_click["intent"], class_click["source_precision"]))
        broad = resolve_keyword(plan, "book")
        self.assertEqual(("outline", "keyword"), (broad["intent"], broad["source_precision"]))
        self.assertEqual({"text": "book", "match": "broad"}, broad["matched"])
        self.assertEqual(plan["intent_groups"][0]["final_url"], phrase["final_url"])
        self.assertEqual(plan["intent_groups"][2]["final_url"], exact["final_url"])
        records.check_shape("page_choice", {key: exact[key] for key in ("page_key", "source_precision", "reason")})

    def test_unmatched_excluded_tied_and_missing_labels_use_the_separate_fallback(self):
        plan = self.plan()
        fallback = plan["keyword_fallback"]
        unmatched = resolve_keyword(plan, "something else entirely")
        self.assertEqual(("fallback", "main", fallback["final_url"], "default"),
                         (unmatched["intent"], unmatched["page_key"], unmatched["final_url"], unmatched["source_precision"]))
        self.assertIn("fallback", unmatched["reason"].lower())
        self.assertIsNone(unmatched["matched"])

        excluded = resolve_keyword(plan, "free template book outline")
        self.assertEqual(("fallback", "default"), (excluded["intent"], excluded["source_precision"]))
        self.assertIn("Negative keywords excluded", excluded["reason"])

        missing = resolve_keyword(plan, "")
        self.assertEqual(("fallback", "default"), (missing["intent"], missing["source_precision"]))
        self.assertIsNone(resolve_keyword(plan, None)["matched"])

        fallback_keyword = resolve_keyword(plan, "class coach stuff")
        self.assertEqual(("fallback", "main", fallback["final_url"]),
                         (fallback_keyword["intent"], fallback_keyword["page_key"], fallback_keyword["final_url"]))
        self.assertIn("separate fallback keyword", fallback_keyword["reason"])

        tied_spec = base_spec()
        tied_spec["intent_groups"] = [
            {"intent": "one", "page_key": "solo", "keywords": [{"text": "write book", "match": "broad"}],
             "negative_keywords": []},
            {"intent": "two", "page_key": "creators", "keywords": [{"text": "book class", "match": "broad"}],
             "negative_keywords": []},
        ]
        tied_spec["keyword_fallback"] = {"keywords": [], "negative_keywords": []}
        tied_plan = build_campaign(tied_spec)
        tied = resolve_keyword(tied_plan, "write book class")
        self.assertEqual(("fallback", "default"), (tied["intent"], tied["source_precision"]))
        self.assertIn("more than one intent group equally", tied["reason"])

    def test_fallback_is_a_required_separate_group_on_the_default_page(self):
        spec = base_spec()
        del spec["keyword_fallback"]
        self.assert_refused(lambda: build_campaign(spec), "keyword_fallback object is required")

        spec = base_spec()
        spec["keyword_fallback"] = "main"
        self.assert_refused(lambda: build_campaign(spec), "keyword_fallback object is required")

        spec = base_spec()
        spec["keyword_fallback"]["page_key"] = "solo"
        self.assert_refused(lambda: build_campaign(spec), "default page 'main'", "not 'solo'")

        spec = base_spec()
        spec["intent_groups"].append({"intent": "fallback", "page_key": "main", "keywords": ["fallback words"],
                                      "negative_keywords": []})
        self.assert_refused(lambda: build_campaign(spec), "reserved for the separate keyword fallback")

        spec = base_spec()
        spec["keyword_fallback"]["keywords"] = [{"text": "book outline", "match": "broad"}]
        self.assert_refused(lambda: build_campaign(spec), "both", "keyword fallback")

        spec = base_spec()
        spec["intent_groups"] = []
        self.assert_refused(lambda: build_campaign(spec), "intent_groups")

        self.assert_refused(lambda: validate_plan({**self.plan(), "keyword_fallback": None}),
                            "keyword_fallback object is required")

    def test_negatives_that_block_their_own_group_are_refused(self):
        spec = base_spec()
        spec["intent_groups"][0]["negative_keywords"] = [{"text": "book", "match": "broad"}]
        self.assert_refused(lambda: build_campaign(spec), "negative keyword 'book'", "blocks", "book")

    def test_duplicate_keywords_across_groups_are_refused(self):
        spec = base_spec()
        spec["intent_groups"][1]["keywords"] = [{"text": "book outline", "match": "broad"}]
        self.assert_refused(lambda: build_campaign(spec), "book outline", "both")

    def test_final_urls_match_each_pages_own_address_and_labels(self):
        plan = self.plan()
        destination = destination_fixture()
        pages = {page["page_key"]: page for page in destination["pages"]}
        for group in (*plan["intent_groups"], plan["keyword_fallback"]):
            page = pages[group["page_key"]]
            self.assertEqual(page["address"], group["page_address"])
            parsed, base = urlsplit(group["final_url"]), urlsplit(page["address"])
            self.assertEqual((base.scheme, base.hostname, base.path), (parsed.scheme, parsed.hostname, parsed.path))
            self.assertEqual(group["audience_tag"], parse_qs(parsed.query).get("aud", [None])[0])

        # The page's own address with an approved tag is accepted directly.
        solo_page = pages["solo"]
        solo_link = LINKS[1]
        built = build_final_url(solo_page, solo_link, tracking_labels())
        self.assertTrue(built.startswith("https://www.example.com/solo?"))
        self.assertEqual(["solo"], parse_qs(urlsplit(built).query)["aud"])

        bad_link = dict(solo_link, address="https://evil.example.com/solo?aud=solo")
        self.assert_refused(lambda: build_final_url(solo_page, bad_link, tracking_labels()), "own Convert & Flow address")
        wrong_tag = dict(solo_link, audience_tag="creators")
        self.assert_refused(lambda: build_final_url(solo_page, wrong_tag, tracking_labels()), "audience tag")
        pick_link = dict(solo_link, address="https://www.example.com/solo?aud=solo&pick=1")
        self.assert_refused(lambda: build_final_url(solo_page, pick_link, tracking_labels()), "pick")
        extra_link = dict(solo_link, address="https://www.example.com/solo?aud=solo&hello=world")
        self.assert_refused(lambda: build_final_url(solo_page, extra_link, tracking_labels()), "hello", "not an approved")
        pii_link = dict(solo_link, address="https://www.example.com/solo?aud=solo&email=person%40example.com")
        self.assert_refused(lambda: build_final_url(solo_page, pii_link, tracking_labels()), "email")
        conflicting = dict(solo_link, address="https://www.example.com/solo?aud=solo&utm_source=facebook")
        self.assert_refused(lambda: build_final_url(solo_page, conflicting, tracking_labels()), "conflicting")

        # Without a google_search link the campaign is refused; a Meta link is not used for Search.
        spec = base_spec()
        spec["links"] = [dict(LINKS[0]), dict(LINKS[1], place="meta"), dict(LINKS[2])]
        self.assert_refused(lambda: build_campaign(spec), "no google_search link", "solo")
        # A draft page takes no traffic and draft pages get no Search campaign link.
        spec = base_spec()
        for page in spec["destination"]["pages"]:
            if page["page_key"] == "creators":
                page["state"] = "draft"
        self.assert_refused(lambda: build_campaign(spec), "creators", "not published")

    def test_tracking_overrides_and_checks(self):
        spec = base_spec()
        spec["tracking_labels"] = {"utm_campaign": "reset-demo", "utm_content": "{creative}", "gclid": "{gclid}"}
        plan = build_campaign(spec)
        labels = plan["tracking_labels"]
        self.assertEqual("reset-demo", labels["utm_campaign"])
        self.assertEqual("{creative}", labels["utm_content"])
        self.assertEqual("{gclid}", labels["gclid"])
        query = parse_qs(urlsplit(plan["intent_groups"][0]["final_url"]).query)
        self.assertEqual(["reset-demo"], query["utm_campaign"])
        self.assertEqual(["{creative}"], query["utm_content"])
        self.assertEqual(["{gclid}"], query["gclid"])
        self.assertEqual("google", labels["utm_source"])

        for override, part in (({"utm_source": "facebook"}, "utm_source must be google"),
                               ({"keyword": "{searchterm}"}, "keyword must be {keyword}"),
                               ({"campaign": "{keyword}"}, "campaign must be"),
                               ({"utm_term": "{campaignid}"}, "utm_term must be {keyword}"),
                               ({"matchtype": "{keyword}"}, "matchtype must be"),
                               ({"utm_campaign": "{unknown}"}, "unknown ValueTrack placeholder"),
                               ({"email": "person@example.com"}, "not an approved Google Search tracking label"),
                               ({"utm_campaign": "person@example.com"}, "personal detail")):
            self.assert_refused(lambda override=override: tracking_labels(override), part)
        missing = dict(DEFAULT_TRACKING_LABELS)
        del missing["ad"]
        self.assert_refused(lambda: check_tracking_labels(missing), "missing tracking label(s): ad")
        self.assert_refused(lambda: check_tracking_labels([]), "tracking_labels must be an object")

    def test_objective_and_location_are_validated_before_handoff(self):
        for objective, part in ((None, "objective is required"), ("", "objective is required"),
                                ("traffic", "Meta objective"), ("awareness", "Meta objective"),
                                ("lead_generation", "Meta objective"), ("search_magic", "not a supported Google Search objective")):
            spec = base_spec()
            spec["objective"] = objective
            self.assert_refused(lambda spec=spec: build_campaign(spec), part)
        self.assertEqual("search_leads", check_objective(" search_leads "))

        for locations, part in ((None, "at least one Google geo target"), ([], "at least one"),
                                ([""], "empty"), (["worldwide"], "default 'worldwide'"),
                                (["*"], "default '*'"), (["New York"], "Google geo target constant"),
                                (["geoTargetConstants/2840", "geoTargetConstants/2840"], "repeats")):
            self.assert_refused(lambda locations=locations: check_locations(locations), part)
        self.assertEqual(["geoTargetConstants/2840", "geoTargetConstants/21137"],
                         check_locations(["geoTargetConstants/2840", "geoTargetConstants/21137"]))

    def test_a_tampered_plan_is_refused(self):
        plan = self.plan()

        def tamper(change):
            bad = copy.deepcopy(plan)
            change(bad)
            return bad

        self.assert_refused(lambda: validate_plan(tamper(lambda p: p["intent_groups"][0].update(
            final_url=p["intent_groups"][0]["final_url"].replace("www.example.com", "evil.example.com")))), "does not match its page address")
        self.assert_refused(lambda: validate_plan(tamper(lambda p: p["intent_groups"][0].update(
            final_url=p["intent_groups"][0]["final_url"].replace("aud=solo", "aud=creators")))), "approved tag")

        def drop_tracking(p):
            group = p["intent_groups"][0]
            parts = urlsplit(group["final_url"])
            pairs = [(k, v) for k, values in parse_qs(parts.query, keep_blank_values=True).items()
                     if k != "utm_source" for v in values]
            group["final_url"] = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs, safe="{}"), ""))
        self.assert_refused(lambda: validate_plan(tamper(drop_tracking)), "missing the tracking label 'utm_source'")
        self.assert_refused(lambda: validate_plan(tamper(lambda p: p["ad"].update(overlay="Outline it"))), "Meta field")
        self.assert_refused(lambda: validate_plan(tamper(lambda p: p["keyword_fallback"].update(intent="other"))), "intent must be 'fallback'")
        self.assert_refused(lambda: validate_plan(tamper(lambda p: p["intent_groups"][0].update(page_key=None))), "names no page")
        self.assert_refused(lambda: validate_plan(tamper(lambda p: p["keyword_fallback"].update(page_key=""))), "names no page")
        self.assert_refused(lambda: resolve_keyword(tamper(lambda p: p["keyword_fallback"].clear()), "book"),
                            "not valid")

    def test_a_fallback_moved_off_the_default_page_is_refused_everywhere(self):
        plan = self.plan()
        solo = plan["intent_groups"][0]
        moved = {key: solo[key] for key in ("page_key", "audience_tag", "page_address", "final_url")}
        address_only = {key: solo[key] for key in ("audience_tag", "page_address", "final_url")}
        for change, part in ((moved, "default page 'main', not 'solo'"),
                             (address_only, "shares the page address of intent 'outline'")):
            bad = copy.deepcopy(plan)
            bad["keyword_fallback"].update(change)
            transport = FakeTransport()
            for call in (lambda: validate_plan(bad), lambda: resolve_keyword(bad, "something else entirely"),
                         lambda: review_only_export(bad),
                         lambda: handoff(bad, binding_fixture(), report_fixture(), transport),
                         lambda: route_request("ads.draft", bad, binding=binding_fixture(),
                                               access_report=report_fixture(), transport=transport)):
                self.assert_refused(call, part)
            self.assertEqual([], transport.calls)
        self.assertEqual("main", plan["default_page_key"])
        without = copy.deepcopy(plan)
        del without["default_page_key"]
        self.assert_refused(lambda: validate_plan(without), "default_page_key is missing")

        # An intent group may still use the default page itself.
        spec = base_spec()
        spec["intent_groups"][1]["page_key"] = "main"
        self.assertEqual("main", build_campaign(spec)["intent_groups"][1]["page_key"])


class TestCapabilityAndHandoff(F18Test):
    """F18-A2: disabled unsupported actions, capability at handoff and the common transport."""

    def test_statuses_name_supported_and_disabled_actions(self):
        transport = FakeTransport()
        statuses = action_statuses(binding_fixture(), report_fixture(), transport)
        for action in SUPPORTED_PROVIDER_ACTIONS:
            self.assertTrue(statuses[action]["available"], action)
        for action, reason in UNSUPPORTED_PROVIDER_ACTIONS.items():
            self.assertFalse(statuses[action]["available"], action)
            self.assertEqual(reason, statuses[action]["reason"])
            self.assertEqual("unsupported", statuses[action]["failure_code"])
        listed = {item["action"]: item for item in disabled_actions(statuses)}
        self.assertEqual(set(UNSUPPORTED_PROVIDER_ACTIONS), set(listed))
        self.assertEqual([], transport.calls)

        blocked = FakeTransport(available=("ads.draft",))
        statuses = action_statuses(binding_fixture(), report_fixture(), blocked)
        self.assertTrue(statuses["ads.draft"]["available"])
        self.assertFalse(statuses["ads.launch"]["available"])
        self.assertIn("not proven for ads.launch", statuses["ads.launch"]["reason"])
        self.assertIn("prove this exact action", statuses["ads.launch"]["reason"])

        no_transport = action_statuses(binding_fixture(), report_fixture())
        for action in SUPPORTED_PROVIDER_ACTIONS:
            self.assertFalse(no_transport[action]["available"])
            self.assertIn("review-only export", no_transport[action]["reason"])

    def test_hidden_capability_gate_is_checked_at_handoff(self):
        plan = self.plan()
        transport = FakeTransport()

        # An operation reported blocked, stale or unknown stays disabled with the report's next step.
        for state in ("blocked", "stale", "unknown"):
            report = report_fixture()
            for operation in report["operations"]:
                if operation["operation"] == "ads.draft":
                    operation.update(state=state, next_step="Connect the Google Ads account.")
            result = handoff(plan, binding_fixture(), report, transport)
            self.assertFalse(result["allowed"])
            self.assertEqual(("refused", "unavailable"), (result["state"], result["failure_code"]))
            self.assertIn(state, result["reasons"][0])
            self.assertIn("Connect the Google Ads account.", result["reasons"][0])
            self.assertEqual([], transport.calls)

        # A missing prerequisite blocks the whole handoff.
        report = report_fixture(missing_prerequisites=["Connect a domain.", "Prove tracking."])
        result = handoff(plan, binding_fixture(), report, transport)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual([], transport.calls)

        # An operation the report does not name is never assumed.
        report = report_fixture()
        report["operations"] = [op for op in report["operations"] if op["operation"] != "ads.draft"]
        result = handoff(plan, binding_fixture(), report, transport)
        self.assertEqual(("refused", "unavailable"), (result["state"], result["failure_code"]))
        self.assertIn("does not name ads.draft", result["reasons"][0])

        # A binding for another channel, without an account, or without the operation blocks.
        cases = (
            (binding_fixture(channel="meta"), "google_search", "not_authorized"),
            (binding_fixture(ad_account_id=None), "names no Google ad account", "missing_prerequisite"),
            (binding_fixture(permitted_operations=["ads.launch"]), "does not permit ads.draft", "not_authorized"),
        )
        for binding, part, code in cases:
            result = handoff(plan, binding, report_fixture(), transport)
            self.assertEqual(("refused", code), (result["state"], result["failure_code"]), binding["channel"])
            self.assertIn(part, result["reasons"][0])
            self.assertEqual([], transport.calls)

    def test_scope_and_domain_must_agree(self):
        plan = self.plan()
        transport = FakeTransport()
        report = report_fixture(binding_id="binding-b")
        result = handoff(plan, binding_fixture(), report, transport)
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("not for one client, location and binding", result["reasons"][0])
        self.assertEqual([], transport.calls)

        result = handoff(plan, binding_fixture(domain="other.example.com"), report_fixture(), transport)
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("other.example.com", result["reasons"][0])
        self.assertEqual([], transport.calls)

        bad_plan = copy.deepcopy(plan)
        bad_plan["client_id"] = "client-b"
        result = handoff(bad_plan, binding_fixture(), report_fixture(), transport)
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("another client, workspace or location", result["reasons"][0])
        self.assertEqual([], transport.calls)

        result = handoff(plan, binding_fixture(domain=None, location_id="location-a"), report_fixture(), transport)
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("names no domain", result["reasons"][0])

    def test_route_request_checks_a_plan_itself_and_trusts_no_caller(self):
        plan = self.plan()
        transport = FakeTransport()
        for payload, binding, part in (
            (dict(plan, client_id="client-b"), binding_fixture(), "another client, workspace or location"),
            (plan, binding_fixture(domain="other.example.com"), "other.example.com"),
        ):
            result = route_request("ads.draft", payload, binding=binding, access_report=report_fixture(),
                                   transport=transport)
            self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), part)
            self.assertIn(part, result["reasons"][0])
        self.assert_refused(lambda: route_request("ads.draft", {"run_id": "run-a"}, binding=binding_fixture(),
                                                  access_report=report_fixture(), transport=transport), "not valid")
        self.assertEqual([], transport.calls)

    def test_unsupported_actions_are_disabled_and_never_sent(self):
        plan = self.plan()
        transport = FakeTransport()
        for action in UNSUPPORTED_PROVIDER_ACTIONS:
            result = handoff(plan, binding_fixture(), report_fixture(), transport, action=action)
            self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]), action)
            self.assertIn(UNSUPPORTED_PROVIDER_ACTIONS[action], result["reasons"][0])
            self.assertIn(action, {item["action"] for item in result["disabled_actions"]})
            self.assertEqual([], transport.calls)
        unknown = route_request("ads.teleport", {}, binding=binding_fixture(), access_report=report_fixture(),
                                transport=transport)
        self.assertEqual(("refused", "unsupported"), (unknown["state"], unknown["failure_code"]))
        self.assertEqual([], transport.calls)
        # Even with a mismatched domain, an unsupported action stays an unsupported refusal.
        other_domain = handoff(plan, binding_fixture(domain="other.example.com"), report_fixture(), transport,
                               action="ads.optimize_for_me")
        self.assertEqual(("refused", "unsupported"), (other_domain["state"], other_domain["failure_code"]))
        self.assertEqual([], transport.calls)

    def test_no_transport_is_review_only_export_and_sends_nothing(self):
        plan = self.plan()
        result = handoff(plan, binding_fixture(), report_fixture())
        self.assertEqual(("review_only_export", "review_only_export", "unavailable"),
                         (result["state"], result["mode"], result["failure_code"]))
        self.assertFalse(result["allowed"])
        self.assertFalse(result["sent"])
        self.assertEqual(review_only_export(plan), result["review_export"])
        self.assertEqual(["review_only_export", GOOGLE_PLACE, plan], [result["review_export"]["mode"],
                                                                      result["review_export"]["channel"],
                                                                      result["review_export"]["plan"]])
        self.assertIn("review-only export", result["reasons"][0])
        self.assertTrue(json.loads(json.dumps(result["review_export"]))["plan"])
        self.assertEqual(set(UNSUPPORTED_PROVIDER_ACTIONS),
                         {item["action"] for item in result["disabled_actions"]} - set(SUPPORTED_PROVIDER_ACTIONS))

    def test_handoff_routes_through_the_common_authorized_transport(self):
        plan = self.plan()
        transport = FakeTransport()
        result = handoff(plan, binding_fixture(), report_fixture(), transport)
        self.assertEqual(("done", "saved_draft", True), (result["state"], result["mode"], result["allowed"]))
        self.assertTrue(result["sent"])
        self.assertEqual(1, len(transport.calls))
        request = transport.calls[0]
        self.assertEqual(("google_search", "ads.draft", "binding-a", "client-a", "run-a"),
                         (request["channel"], request["action"], request["binding_id"], request["client_id"], request["run_id"]))
        self.assertEqual(plan, request["payload"])
        self.assertEqual([], request["approval_refs"])
        self.assertEqual("draft-1", result["provider_result"]["draft_ref"])
        self.assertIn("ads.draft", transport.capabilities)
        self.assertNotIn("ads.optimize_for_me", transport.capabilities)
        self.assertEqual("ads.draft", request["action"])
        self.assertEqual("saved_draft", result["mode"])

        read = route_request("ads.read_delivery", {"run_id": "run-a", "period": tables.examples()["shapes"]["reconciliation"]["period"]},
                             binding=binding_fixture(), access_report=report_fixture(), transport=transport)
        self.assertEqual("done", read["state"])
        self.assertEqual("ads.read_delivery", transport.calls[1]["action"])
        self.assertEqual(["save_draft", "read_delivery"], transport.methods)

    def test_search_uses_the_f16_connection_shape(self):
        plan, period = self.plan(), tables.examples()["shapes"]["reconciliation"]["period"]
        calls = []

        class F16Shape:
            """Only what Search may meet of F16's connection, answering as F16 reads it."""

            def proven_for(self, action):
                return action != "ads.launch"

            def save_draft(self, payload):
                calls.append(("save_draft", payload))
                return {"saved": True, "draft_ref": "draft-7"}

            def read_delivery(self, payload):
                calls.append(("read_delivery", payload))
                return copy.deepcopy(READING)

            launch = lambda self, payload: calls.append(("launch", payload))  # noqa: E731 - see FakeTransport

        given = {"binding": binding_fixture(), "access_report": report_fixture(), "transport": F16Shape()}
        draft = route_request("ads.draft", plan, **given)
        self.assertEqual(("done", True, True, "saved_draft", "draft-7"),
                         (draft["state"], draft["allowed"], draft["sent"], draft["mode"],
                          draft["provider_result"]["draft_ref"]))
        read = route_request("ads.read_delivery", {"run_id": "run-a", "period": period}, **given)
        self.assertEqual(("done", True, READING), (read["state"], read["sent"], read["provider_result"]))
        self.assertEqual(["save_draft", "read_delivery"], [method for method, _ in calls])
        self.assertEqual(plan, calls[0][1]["payload"])
        # F16's connection reads a delivery request by these four names.
        self.assertEqual({"channel": "google_search", "period": period, "ad_workspace_id": "ad-workspace-1",
                          "ad_account_id": "ad-account-1"},
                         {key: calls[1][1][key] for key in ("channel", "period", "ad_workspace_id", "ad_account_id")})

        # proven_for is asked for the exact action, and only True opens it.
        self.assertFalse(action_statuses(binding_fixture(), report_fixture(), F16Shape())["ads.launch"]["available"])
        for answer in (False, None, "yes", {"state": "available"}):
            unproven = F16Shape()
            unproven.proven_for = lambda action, answer=answer: answer
            result = route_request("ads.draft", plan, **{**given, "transport": unproven})
            self.assertEqual(("refused", "unavailable", False),
                             (result["state"], result["failure_code"], result["sent"]), answer)
        self.assertEqual(2, len(calls))

    def test_an_f16_answer_without_its_proof_is_never_done(self):
        def answering(value):
            def method(_):
                if isinstance(value, Exception):
                    raise value
                return value
            transport = FakeTransport()
            transport.save_draft = transport.read_delivery = method
            return transport

        both = (("ads.draft", self.plan()), ("ads.read_delivery", {"run_id": "run-a"}))
        for value, state, code, sent in (
            (None, "unknown", "unknown_outcome", True),
            ("saved", "unknown", "unknown_outcome", True),
            ({}, "unknown", "unknown_outcome", True),
            ({"state": "done"}, "unknown", "unknown_outcome", True),
            ({"saved": True, "draft_ref": None}, "unknown", "unknown_outcome", True),
            ({"saved": True, "draft_ref": "no spaces allowed"}, "unknown", "unknown_outcome", True),
            ({"saved": "yes", "draft_ref": "draft-1"}, "unknown", "unknown_outcome", True),
            ({**READING, "saved": True, "draft_ref": "draft-1", "state": "timeout"}, "unknown", "unknown_outcome", True),
            ({**READING, "platform_status": "running"}, "unknown", "unknown_outcome", True),
            ({"platform_status": "live", "reading": {"total": 1}}, "unknown", "unknown_outcome", True),
            (TimeoutError("no answer"), "unknown", "unknown_outcome", True),
            (OSError("cut off"), "unknown", "unknown_outcome", True),
            ({"refused": True}, "refused", "provider_refused", True),
            ({"state": "refused"}, "refused", "provider_refused", True),
            (Refusal("PLAi says no"), "refused", "provider_refused", True),
            (NotAvailable("not connected"), "refused", "unavailable", False),
        ):
            for action, payload in both:
                result = route_request(action, payload, binding=binding_fixture(), access_report=report_fixture(),
                                       transport=answering(value))
                self.assertEqual((state, code, sent, False),
                                 (result["state"], result["failure_code"], result["sent"], result["allowed"]),
                                 (action, value))
                self.assertTrue(result["reasons"], (action, value))
        with self.assertRaises(KeyError):  # a bug in the connection is not swallowed
            route_request("ads.draft", self.plan(), binding=binding_fixture(), access_report=report_fixture(),
                          transport=answering(KeyError("bug")))

    def test_search_launch_is_never_sent_from_here(self):
        transport = FakeTransport()
        clock, _, authority, command, obj = authority_fixture()
        given = {"binding": binding_fixture(), "access_report": report_fixture(), "transport": transport,
                 "authority": authority, "command": command, "object_ref": obj, "amount": BUDGET, "now": clock.time}
        plan = self.plan()
        for _ in range(2):  # the same launch command twice: neither is sent
            ready = route_request("ads.launch", plan, **given)
            self.assertEqual(("ready_for_launch", True, False, None, None),
                             (ready["state"], ready["allowed"], ready["sent"], ready["failure_code"],
                              ready["provider_result"]))
            self.assertEqual(("ads.launch", ["approval-1"], plan),
                             (ready["request"]["action"], ready["request"]["approval_refs"], ready["request"]["payload"]))
            self.assertIn("Plai.handle", ready["recovery_action"])
        self.assertEqual(([], []), (transport.methods, transport.calls))

        # Without the owner's grant, or without a proven connection, it does not get that far.
        no_grant = route_request("ads.launch", plan, **{**given, "command": dict(command, approval_refs=[])})
        self.assertEqual(("refused", "not_authorized"), (no_grant["state"], no_grant["failure_code"]))
        unproven = route_request("ads.launch", plan, **{**given, "transport": FakeTransport(available=("ads.draft",))})
        self.assertEqual(("refused", "unavailable"), (unproven["state"], unproven["failure_code"]))
        nothing = route_request("ads.launch", plan, **{**given, "transport": None})
        self.assertEqual("review_only_export", nothing["state"])

    def test_launch_needs_its_own_paid_launch_grant_and_budget(self):
        plan = self.plan()
        transport = FakeTransport()

        refused = handoff(plan, binding_fixture(), report_fixture(), transport, action="ads.launch",
                          amount=BUDGET)
        self.assertEqual(("refused", "not_authorized"), (refused["state"], refused["failure_code"]))
        self.assertIn("paid_launch grant", refused["reasons"][0])
        self.assertEqual([], transport.calls)

        ready = self.attempt_handoff(transport, authority_fixture())
        self.assertEqual("ready_for_launch", ready["state"], ready["reasons"])
        self.assertEqual([], transport.calls)
        self.assertEqual(["approval-1"], ready["request"]["approval_refs"])
        self.assertEqual("ads.launch", ready["request"]["action"])

        more, euros = {"amount_minor": 5001, "currency": "USD"}, {"amount_minor": 5000, "currency": "EUR"}
        _, _, _, command, _ = authority_fixture()
        for approval, changes, part in (
            ({"status": "pending"}, {}, "the approval is pending"),
            ({"expires": "2026-12-22T14:00:00Z"}, {}, "it has run out"),
            ({"kind": "publish"}, {}, "it is for another action"),
            ({"action": "page.publish"}, {}, "it is for another action"),
            ({}, {"amount": None}, "explicit budget amount"),
            ({}, {"amount": more}, "explicit budget amount"),
            ({}, {"amount": more, "command": dict(command, inputs=dict(command["inputs"], budget=more))},
             "does not cover this amount"),
            ({}, {"amount": euros, "command": dict(command, inputs=dict(command["inputs"], budget=euros))},
             "does not cover this amount"),
            ({}, {"authority": None}, "paid_launch grant"),
            ({}, {"command": None}, "paid_launch grant"),
            ({}, {"object_ref": None}, "paid_launch grant"),
        ):
            bad = self.attempt_handoff(transport, authority_fixture(**approval), **changes)
            self.assertEqual(("refused", "not_authorized"), (bad["state"], bad["failure_code"]), part)
            self.assertIn(part, bad["reasons"][0])
            self.assertEqual([], transport.calls, part)

    def attempt_handoff(self, transport, fixture, **changes):
        """An ads.launch handoff of the good plan under this approval, with some arguments changed."""
        clock, _, authority, command, obj = fixture
        given = {"authority": authority, "command": command, "object_ref": obj, "amount": BUDGET, "now": clock.time}
        return handoff(self.plan(), binding_fixture(), report_fixture(), transport, action="ads.launch",
                       **{**given, **changes})

    def test_a_fabricated_or_wrong_object_grant_launches_nothing(self):
        plan = self.plan()
        transport = FakeTransport()
        never = {"kind": "ad_set", "id": "ads-never-approved", "revision": 1}
        forged = dict(tables.examples()["shapes"]["grant"], kind="paid_launch", action="ads.launch", object=never,
                      amount=BUDGET)
        # A grant a caller holds is no longer an input at all.
        for call in (lambda: handoff(plan, binding_fixture(), report_fixture(), transport, action="ads.launch",
                                     grant=forged, amount=BUDGET, now=NOW),
                     lambda: route_request("ads.launch", plan, binding=binding_fixture(), access_report=report_fixture(),
                                           transport=transport, grant=forged, amount=BUDGET, now=NOW)):
            with self.assertRaises(TypeError):
                call()
        self.assertEqual([], transport.calls)

        fixture = authority_fixture()
        _, approvals, _, command, obj = fixture
        other_run = approvals.read("client-a", "approval-1")
        approvals.plant(dict(other_run, approval_id="approval-2", run_id="run-b"))
        never_target = {"kind": "ad_set", "id": never["id"]}

        class WrongAuthority:
            def check(self, *_, **__):
                return forged

        for changes, part in (
            ({"command": dict(command, approval_refs=["approval-404"])}, "no such approval"),
            ({"command": dict(command, approval_refs=[])}, "names no approval"),
            # The owner never said yes to this object, or to this revision of it.
            ({"command": dict(command, target=never_target), "object_ref": never}, "another thing"),
            ({"object_ref": dict(obj, revision=2)}, "another version"),
            # The approved object is named, but the command launches a different one.
            ({"command": dict(command, target=never_target)}, "not the one the command launches"),
            ({"object_ref": never}, "not the one the command launches"),
            ({"authority": WrongAuthority()}, "another object"),
            # A real yes for another campaign, client, binding or action does not launch this plan.
            ({"command": dict(command, run_id="run-b", approval_refs=["approval-2"])}, "another client, binding or campaign"),
            ({"command": dict(command, client_id="client-b")}, "another client, binding or campaign"),
            ({"command": dict(command, binding_id="binding-b")}, "another client, binding or campaign"),
            ({"command": contract_tests.command("ads.draft", approval_refs=["approval-1"])}, "not an ads.launch command"),
        ):
            result = self.attempt_handoff(transport, fixture, **changes)
            self.assertEqual(("refused", "not_authorized", False),
                             (result["state"], result["failure_code"], result["sent"]), part)
            self.assertIn(part, result["reasons"][0])
            self.assertEqual([], transport.calls, part)
        self.assert_refused(lambda: self.attempt_handoff(transport, fixture, object_ref={"kind": "ad_set"}), "invalid object")
        self.assertEqual([], transport.calls)

    def test_the_launch_approval_is_read_again_at_the_moment_of_action(self):
        transport = FakeTransport()
        fixture = authority_fixture(expires="2026-12-22T14:31:00Z")
        clock, _, authority, command, obj = fixture
        authority.check(command, "paid_launch", obj, amount=BUDGET)
        clock.forward(120)
        late = self.attempt_handoff(transport, fixture)
        self.assertEqual(("refused", "not_authorized"), (late["state"], late["failure_code"]))
        self.assertIn("it has run out", late["reasons"][0])
        self.assertEqual([], transport.calls)

    def test_handoff_never_rewrites_live_by_itself(self):
        plan = self.plan()
        transport = FakeTransport()
        result = handoff(plan, binding_fixture(), report_fixture(), transport)
        self.assertEqual("done", result["state"])
        self.assertEqual(["ads.draft"], [call["action"] for call in transport.calls])
        self.assertNotIn(LIVE_REWRITE_ACTION, [call["action"] for call in transport.calls])
        self.assertNotIn("ads.optimize_for_me", [call["action"] for call in transport.calls])

    def test_handoff_refuses_a_broken_plan_before_it_touches_the_transport(self):
        plan = self.plan()
        plan["intent_groups"][0]["final_url"] = plan["intent_groups"][0]["final_url"].replace(
            "www.example.com", "evil.example.com")
        transport = FakeTransport()
        self.assert_refused(lambda: handoff(plan, binding_fixture(), report_fixture(), transport),
                            "does not match its page address")
        self.assertEqual([], transport.calls)
        self.assert_refused(lambda: route_request("ads.draft", [], binding=binding_fixture(),
                                                 access_report=report_fixture(), transport=transport),
                            "object payload")
        self.assertEqual([], transport.calls)


class TestLiveRewriteGuard(F18Test):
    """F18-A2: no unapproved live rewrite."""

    def change(self):
        return {"kind": "keywords",
                "before": [{"text": "book outline", "match": "phrase"}],
                "after": [{"text": "book outline", "match": "phrase"}, {"text": "outline my book", "match": "broad"}]}

    def test_live_rewrite_is_refused_without_a_current_owner_grant(self):
        transport = FakeTransport()
        clock, approvals, authority, command, obj = authority_fixture(status="pending")
        result = apply_live_rewrite(self.change(), command=command, authority=authority, object_ref=obj,
                                    transport=transport, amount=BUDGET, now=clock.time)
        self.assertEqual(("refused", "not_authorized", False, None),
                         (result["state"], result["failure_code"], result["sent"], result["request"]))
        self.assertEqual([], transport.calls)

        empty = apply_live_rewrite(self.change(), command=dict(command, approval_refs=[]), authority=authority,
                                   object_ref=obj, transport=transport, amount=BUDGET, now=clock.time)
        self.assertEqual(("refused", "not_authorized"), (empty["state"], empty["failure_code"]))
        self.assertEqual([], transport.calls)

        # The rewrite path is only for ads.launch under a paid_launch grant, never another action.
        wrong_command = contract_tests.command("campaign.set_mode", approval_refs=["approval-1"])
        other = apply_live_rewrite(self.change(), command=wrong_command, authority=authority, object_ref=obj,
                                   transport=transport, now=clock.time)
        self.assertEqual(("refused", "not_authorized"), (other["state"], other["failure_code"]))
        self.assertEqual([], transport.calls)

        # A malformed change is refused before authority is asked.
        for bad, part in (({"kind": "bids", "before": [], "after": []}, "not 'bids'"),
                          ({"kind": "headlines", "before": list(HEADLINES), "after": ["One", "Two"]}, "3 to 15 headlines"),
                          ({"kind": "keywords", "before": [], "after": []}, "no keywords"),
                          ({"kind": "locations", "before": ["geoTargetConstants/2840"], "after": ["worldwide"]}, "default 'worldwide'"),
                          ({"kind": "keywords", "before": self.change()["before"], "after": self.change()["before"]}, "changes nothing"),
                          ({"kind": "keywords", "before": [], "after": [], "extra": 1}, "unknown field")):
            self.assert_refused(lambda bad=bad: apply_live_rewrite(
                bad, command=command, authority=authority, object_ref=obj, transport=transport, now=clock.time), part)

    def test_live_rewrite_with_a_current_owner_grant_is_checked_and_handed_back_unsent(self):
        transport = FakeTransport()
        clock, approvals, authority, command, obj = authority_fixture()
        result = apply_live_rewrite(self.change(), command=command, authority=authority, object_ref=obj,
                                    transport=transport, amount=BUDGET, now=clock.time)
        # F16's connection has no method that edits a live campaign, whatever it says it has proven.
        self.assertEqual(("refused", "unsupported", False), (result["state"], result["failure_code"], result["sent"]))
        self.assertIn("no way to change a live campaign", result["reasons"][0])
        self.assertEqual([], transport.calls)
        request = result["request"]
        self.assertEqual(LIVE_REWRITE_ACTION, request["action"])
        self.assertEqual(["approval-1"], request["approval_refs"])
        self.assertEqual(obj, request["object_ref"])
        self.assertEqual(self.change()["kind"], request["change"]["kind"])
        self.assertEqual(2, len(request["change"]["after"]))

        # A transport that has not proven live edits keeps the rewrite switched off.
        blocked = FakeTransport(available=("ads.draft",))
        result = apply_live_rewrite(self.change(), command=command, authority=authority, object_ref=obj,
                                    transport=blocked, amount=BUDGET, now=clock.time)
        self.assertEqual(("refused", "unavailable"), (result["state"], result["failure_code"]))
        self.assertIn("ads.live_rewrite", result["reasons"][0])
        self.assertEqual([], blocked.calls)

        # No transport at all is review-only; nothing is sent.
        none = apply_live_rewrite(self.change(), command=command, authority=authority, object_ref=obj,
                                  transport=None, amount=BUDGET, now=clock.time)
        self.assertEqual(("review_only_export", False),
                         (none["state"], none["sent"]))
        self.assertEqual("review_only_export", none["mode"])

    def test_an_expired_grant_cannot_rewrite_live(self):
        transport = FakeTransport()
        clock, approvals, authority, command, obj = authority_fixture(expires="2026-12-22T14:00:00Z")
        with self.assertRaises(NotAuthorized):
            authority.check(command, "paid_launch", obj, amount=BUDGET)
        result = apply_live_rewrite(self.change(), command=command, authority=authority, object_ref=obj,
                                    transport=transport, amount=BUDGET, now=clock.time)
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual([], transport.calls)

        # The same expired yes does not launch either.
        expired_result = handoff(self.plan(), binding_fixture(), report_fixture(), transport,
                                 action="ads.launch", authority=authority, command=command, object_ref=obj,
                                 amount=BUDGET, now=clock.time)
        self.assertEqual(("refused", "not_authorized"), (expired_result["state"], expired_result["failure_code"]))
        self.assertEqual([], transport.calls)

    def test_the_automatic_optimizer_is_always_disabled(self):
        transport = FakeTransport(available=("ads.draft", "ads.launch", "ads.read_delivery", "ads.live_rewrite"))
        statuses = action_statuses(binding_fixture(), report_fixture(), transport)
        self.assertFalse(statuses["ads.optimize_for_me"]["available"])
        self.assertIn("Automatic live rewrites are switched off", statuses["ads.optimize_for_me"]["reason"])
        result = route_request("ads.optimize_for_me", {}, binding=binding_fixture(), access_report=report_fixture(),
                               transport=transport)
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))
        self.assertEqual([], transport.calls)
        self.assertEqual([], [call for call in transport.calls if call["action"] == "ads.optimize_for_me"])


if __name__ == "__main__":
    unittest.main()
