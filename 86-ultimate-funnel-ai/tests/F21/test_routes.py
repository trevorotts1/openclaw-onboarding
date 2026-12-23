"""F21-A1 to F21-A4: promise routing and unknown sources, the page choice, the audience tag and the link list."""
import copy
import sys
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.routes import rules  # noqa: E402
from ufa.campaign.routes.module import Routes  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.core.contracts.contract_tests import example, shape  # noqa: E402
from ufa.core.contracts.interfaces import NoClient  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, StoreStandIn  # noqa: E402

# 2027-01-05 is a Tuesday: outside the dates, days and hours rules used below unless a test asks for them.
BASELINE = {"device": "tablet", "local_time": "2027-01-05T15:00"}


def page(key, rules=None, state="published", address=None, versions=None):
    return {"page_key": key, "address": address if address is not None else f"https://www.example.com/{key}",
            "rules": dict(rules or {}), "state": state,
            "versions": versions or [{"version": "A", "revision": 1, "page_id": None}]}


def two_versions():
    return [{"version": "A", "revision": 1, "page_id": "page-1"}, {"version": "B", "revision": 1, "page_id": "page-2"}]


def dest(pages, *, default="main", tags=("solo", "creators"), **changes):
    return example("destination", pages=list(pages), default_page_key=default, approved_tags=list(tags), **changes)


def click(**changes):
    return shape("click", **changes)


def saved(*destinations):
    """A store holding these Destinations and a Routes over it."""
    now = Clock()
    store = StoreStandIn(now=now)
    for item in destinations:
        store.put("destination", item)
    return Routes(store, now=now), store


def save_command(target_id="destination-1", destination_id=None, expected_revision=0, command_id="command-1",
                 request_key="request-1", **changes):
    """A valid destination.save Command for client-a / run-a, ready for Routes.handle."""
    asked = contract_tests.command("destination.save", command_id=command_id, request_key=request_key)
    asked["target"] = {"kind": "destination", "id": target_id}
    asked["expected_revision"] = expected_revision
    asked["inputs"]["destination_id"] = destination_id
    asked["inputs"].update(changes)
    return asked


def address_of(destination, key):
    return next(p["address"] for p in destination["pages"] if p["page_key"] == key)


class TestRoutesContract(contract_tests.RoutesContract, unittest.TestCase):
    """The frozen Routes contract, the same class the stand-in passes."""

    def make(self, world, destination=None):
        now = Clock()
        store = StoreStandIn(now=now)
        if destination is not None:
            store.put("destination", destination)
        return Routes(store, now=now)


class TestResolution(unittest.TestCase):
    """F21-A1: resolution precedence, tampered or unknown inputs and the safe default."""

    def rich(self):
        return dest([
            page("main"),
            page("solo", {"audience_tag": "solo"}),
            page("group", {"ad_group": ["grp-1"]}),
            page("ad", {"ad": ["ad-1"]}),
            page("keyword", {"keyword": ["book"]}),
            page("campaign", {"campaign": ["camp-1"]}),
        ])

    def test_each_signal_resolves_at_its_own_precision(self):
        routes, _ = saved(self.rich())
        cases = [
            ({"aud": "solo", "pick": "1"}, "own_answer"),
            ({"aud": "solo"}, "ad_set"),
            ({"ad_group": "grp-1"}, "ad_set"),
            ({"ad": "ad-1"}, "ad"),
            ({"keyword": "book"}, "keyword"),
            ({"campaign": "camp-1"}, "campaign"),
        ]
        for labels, precision in cases:
            found = routes.resolve("client-a", "run-a", labels)
            self.assertEqual(("destination-1", "promise-1", precision, 1),
                             (found["destination_id"], found["promise_id"], found["source_precision"], found["link_version"]), labels)

    def test_the_tag_outranks_a_more_specific_untagged_page(self):
        routes, _ = saved(dest([
            page("main"),
            page("solo", {"audience_tag": "solo"}),
            page("book", {"keyword": ["book"], "ad": ["ad-1"]}),
        ]))
        found = routes.resolve("client-a", "run-a", {"aud": "solo", "keyword": "book", "ad": "ad-1"})
        self.assertEqual("ad_set", found["source_precision"])

    def test_the_ad_outranks_the_keyword_and_the_campaign(self):
        routes, _ = saved(dest([page("main"), page("ad", {"ad": ["ad-1"]}), page("keyword", {"keyword": ["book"]}),
                                page("campaign", {"campaign": ["camp-1"]})]))
        self.assertEqual("ad", routes.resolve("client-a", "run-a", {"ad": "ad-1", "keyword": "book", "campaign": "camp-1"})["source_precision"])
        self.assertEqual("keyword", routes.resolve("client-a", "run-a", {"keyword": "book", "campaign": "camp-1"})["source_precision"])
        self.assertEqual("campaign", routes.resolve("client-a", "run-a", {"campaign": "camp-1"})["source_precision"])

    def test_missing_unknown_or_tampered_labels_give_the_safe_default(self):
        routes, _ = saved(self.rich())
        for labels in ({}, None, "text", 7, [], {"aud": "nobody"}, {"keyword": "nope"}, {"aud": ["solo"]}, {"keyword": 3},
                       {"aud": "solo "}, {"pick": "1"}, {"unknown_key": "x"}):
            found = records.check_shape("resolved_source", routes.resolve("client-a", "run-a", labels))
            self.assertEqual(("destination-1", "default"), (found["destination_id"], found["source_precision"]), repr(labels))

    def test_no_matching_page_and_no_owner_approved_default_is_unknown(self):
        routes, _ = saved(dest([], default=None))
        for labels in ({"aud": "creators"}, {"keyword": "nope"}, {"aud": "solo", "pick": "1"}):
            found = routes.resolve("client-a", "run-a", labels)
            self.assertEqual({"promise_id": None, "destination_id": None, "source_precision": "unknown", "link_version": None},
                             found, labels)

    def test_an_owner_approved_default_catches_the_unknown_click_and_is_marked_so(self):
        defaulted = dest([], default=None, destination_id="destination-2", promise_id="promise-2", link_version=4,
                         approved_default={"target": {"kind": "page", "ref": "page-main"}, "approval_id": "approval-7"})
        routes, _ = saved(defaulted)
        for labels in ({"aud": "nobody"}, {"keyword": "nope"}):
            found = routes.resolve("client-a", "run-a", labels)
            self.assertEqual(("promise-2", "destination-2", "default", 4),
                             (found["promise_id"], found["destination_id"], found["source_precision"], found["link_version"]))
        # a destination whose owner has not approved a default still hands an unknown click to its own default page, marked so
        unapproved = dest([page("main"), page("solo", {"audience_tag": "solo"})], destination_id="destination-3", promise_id="promise-3")
        routes, _ = saved(unapproved)
        found = routes.resolve("client-a", "run-a", {"aud": "nobody"})
        self.assertEqual(("promise-3", "destination-3", "default"), (found["promise_id"], found["destination_id"], found["source_precision"]))

    def test_two_promises_fitting_equally_are_a_conflict_and_give_the_default_or_unknown(self):
        one = dest([page("main"), page("k", {"keyword": ["book"]})], destination_id="destination-1", promise_id="promise-1")
        two = dest([page("main"), page("k", {"campaign": ["reset"]})], destination_id="destination-2", promise_id="promise-2")
        routes_only_one, _ = saved(one)
        routes_two, _ = saved(one, two)
        # keyword=book fits page k of one; campaign=reset fits page k of two: a conflict, so neither promise is claimed
        self.assertEqual("unknown", routes_two.resolve("client-a", "run-a", {"keyword": "book", "campaign": "reset"})["source_precision"])
        # each ruleless main page fits everyone equally too: the same tie
        self.assertEqual("unknown", routes_two.resolve("client-a", "run-a", {})["source_precision"])
        self.assertEqual("default", routes_only_one.resolve("client-a", "run-a", {})["source_precision"])
        approved = copy.deepcopy(two)
        approved["approved_default"]["approval_id"] = "approval-7"
        routes, _ = saved(one, approved)
        found = routes.resolve("client-a", "run-a", {"keyword": "book", "campaign": "reset"})
        self.assertEqual(("destination-2", "promise-2", "default"),
                         (found["destination_id"], found["promise_id"], found["source_precision"]))

    def test_labels_that_fit_no_page_at_all_never_invent_a_promise(self):
        routes, _ = saved(dest([], default=None))
        for labels in ({"keyword": "nope"}, {"keyword": "book", "ad": "ad-other"}, None, 7):
            found = routes.resolve("client-a", "run-a", labels)
            self.assertIsNone(found["promise_id"], labels)
            self.assertEqual("unknown", found["source_precision"], labels)

    def test_resolution_is_scoped_to_the_client_and_the_run(self):
        routes, _ = saved(dest([page("main"), page("solo", {"audience_tag": "solo"})]))
        self.assertIsNone(routes.resolve("client-b", "run-a", {"aud": "solo"})["promise_id"])
        self.assertIsNone(routes.resolve("client-a", "run-b", {"aud": "solo"})["promise_id"])
        self.assertEqual("unknown", routes.resolve("client-b", "run-a", {"aud": "solo"})["source_precision"])
        for blank in ("", None, "   "):
            with self.assertRaises(NoClient):
                routes.resolve(blank, "run-a", {})

    def test_a_tampered_stored_destination_is_refused_not_trusted(self):
        bad = self.rich()
        bad["pages"][1]["rules"]["audience_tag"] = "not-approved"
        with self.assertRaises(records.ContractError):
            rules.resolve_source([bad], {"aud": "solo"})
        with self.assertRaises(records.ContractError):
            rules.choose_page(bad, click())
        with self.assertRaises(records.ContractError):
            rules.links_for(bad)

    def test_resolution_is_the_same_answer_every_time(self):
        routes, _ = saved(self.rich())
        first = routes.resolve("client-a", "run-a", {"aud": "solo", "keyword": "book"})
        self.assertEqual(first, routes.resolve("client-a", "run-a", {"aud": "solo", "keyword": "book"}))


class TestPageChoice(unittest.TestCase):
    """F21-A3: every set section must match, the closest fit wins, equal fits share traffic, a returning
    visitor keeps the page first shown, no match gets the default, the default carries no rules, only a
    published page takes traffic, and place is refused as a rule section with the reason."""

    def test_every_section_a_page_has_set_must_match(self):
        monday = rules.WEEKDAYS[date(2026, 12, 21).weekday()]
        destination = dest([
            page("main"),
            page("phone", {"device": ["phone"]}),
            page("dates", {"dates": {"from": "2026-12-01", "to": "2026-12-15"}}),
            page("days", {"days": [monday]}),
            page("hours", {"hours": [9, 10]}),
            page("words", {"keyword": ["book", "outline"]}),
            page("both", {"keyword": ["book"], "device": ["phone"]}),
        ])
        routes, _ = saved(destination)
        cases = [
            ({"device": "phone"}, "phone"),
            ({"device": "desktop"}, "main"),
            ({"local_time": "2026-12-10T15:00"}, "dates"),
            ({"local_time": "2027-01-01T00:00"}, "main"),
            ({"local_time": "2026-12-21T15:00"}, "days"),
            ({"local_time": "2027-01-05T09:30"}, "hours"),
            ({"local_time": "2027-01-05T15:00"}, "main"),
            ({"labels": {"keyword": "outline"}}, "words"),
            ({"labels": {"keyword": "other"}}, "main"),
            ({"labels": {"keyword": "book"}, "device": "phone"}, "both"),
            ({"labels": {"keyword": "book"}, "device": "desktop"}, "words"),
        ]
        for changes, expected in cases:
            found = routes.choose_page(destination, click(**{**BASELINE, **changes}))
            self.assertEqual(expected, found["page_key"], changes)
            records.check_shape("page_choice", found)

    def test_each_rule_section_on_its_own_chooses_its_page(self):
        destination = dest([
            page("main"),
            page("ad", {"ad": ["ad-1"]}),
            page("campaign", {"campaign": ["camp-1"]}),
            page("group", {"ad_group": ["grp-1"]}),
            page("weekend", {"days": ["sat", "sun"]}),
        ])
        routes, _ = saved(destination)
        cases = [
            ({"labels": {"ad": "ad-1"}}, "ad", "ad"),
            ({"labels": {"campaign": "camp-1"}}, "campaign", "campaign"),
            ({"labels": {"ad_group": "grp-1"}}, "group", "ad_set"),
            ({"local_time": "2026-12-26T12:00"}, "weekend", "visit"),
            ({"local_time": "2026-12-22T09:30"}, "main", "default"),
        ]
        for changes, key, precision in cases:
            found = routes.choose_page(destination, click(**{**BASELINE, **changes}))
            self.assertEqual((key, precision), (found["page_key"], found["source_precision"]), changes)

    def test_the_closest_fit_wins(self):
        destination = dest([
            page("main"),
            page("broad", {"campaign": ["c1"]}),
            page("narrow", {"campaign": ["c1"], "device": ["phone"]}),
        ])
        routes, _ = saved(destination)
        narrow = routes.choose_page(destination, click(**{**BASELINE, "labels": {"campaign": "c1"}, "device": "phone"}))
        self.assertEqual(("narrow", "campaign"), (narrow["page_key"], narrow["source_precision"]))
        broad = routes.choose_page(destination, click(**{**BASELINE, "labels": {"campaign": "c1"}, "device": "desktop"}))
        self.assertEqual(("broad", "campaign"), (broad["page_key"], broad["source_precision"]))
        self.assertIn("fits the click best", narrow["reason"])

    def test_equal_fits_share_traffic_evenly_and_the_same_visit_keeps_its_page(self):
        destination = dest([page("main"), page("alpha", {"keyword": ["book"]}), page("beta", {"keyword": ["book"]})])
        routes, _ = saved(destination)
        picks = [routes.choose_page(destination, click(**{**BASELINE, "labels": {"keyword": "book"}, "share_key": f"visit-{n}"}))["page_key"]
                 for n in range(200)]
        self.assertEqual({"alpha", "beta"}, set(picks), "every equal fit takes a share of the traffic")
        self.assertLess(abs(picks.count("alpha") - picks.count("beta")), 40, "the shares are about even")
        self.assertNotIn("main", picks)
        again = routes.choose_page(destination, click(**{**BASELINE, "labels": {"keyword": "book"}, "share_key": "visit-7"}))
        self.assertEqual(picks[7], again["page_key"], "the same visit key always gets the same page")
        self.assertIn("fit equally", again["reason"])

    def test_a_returning_visitor_keeps_the_page_first_shown(self):
        destination = dest([
            page("main"),
            page("broad", {"keyword": ["book"]}),
            page("close", {"keyword": ["book"], "device": ["phone"]}),
        ])
        routes, _ = saved(destination)
        fresh = routes.choose_page(destination, click(**{**BASELINE, "labels": {"keyword": "book"}, "device": "phone"}))
        self.assertEqual(("close", "keyword"), (fresh["page_key"], fresh["source_precision"]))
        back = routes.choose_page(destination, click(**{**BASELINE, "labels": {"keyword": "book"}, "device": "phone",
                                                        "remembered_page": "broad"}))
        self.assertEqual(("broad", "visit"), (back["page_key"], back["source_precision"]))
        self.assertIn("before", back["reason"])

    def test_a_remembered_page_that_is_gone_or_unpublished_is_ignored(self):
        destination = dest([page("main"), page("solo", {"audience_tag": "solo"}),
                            page("creators", {"audience_tag": "creators"}, state="draft")])
        routes, _ = saved(destination)
        for remembered in ("creators", "ghost"):
            found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo"}, "remembered_page": remembered}))
            self.assertEqual(("solo", "ad_set"), (found["page_key"], found["source_precision"]), remembered)

    def test_no_match_gets_the_default_and_only_a_published_page_takes_traffic(self):
        destination = dest([
            page("main"),
            page("draftbest", {"keyword": ["book"], "device": ["phone"]}, state="draft"),
            page("retired", {"keyword": ["book"]}, state="retired"),
        ])
        routes, _ = saved(destination)
        found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"keyword": "book"}, "device": "phone"}))
        self.assertEqual(("main", "default"), (found["page_key"], found["source_precision"]))
        self.assertIn("Nothing fits better", found["reason"])
        for key in ("draftbest", "retired", "ghost"):
            self.assertEqual({"takes_traffic": False, "versions": []}, routes.page_versions(destination, key, None), key)

    def test_a_destination_with_no_audience_pages_has_no_page_to_choose(self):
        destination = dest([], default=None)
        routes, _ = saved(destination)
        found = routes.choose_page(destination, click())
        self.assertEqual((None, "default"), (found["page_key"], found["source_precision"]))
        self.assertEqual({"takes_traffic": False, "versions": []}, routes.page_versions(destination, None, None))

    def test_a_draft_default_never_takes_traffic(self):
        destination = dest([page("main", state="draft"), page("solo", {"audience_tag": "solo"})])
        routes, _ = saved(destination)
        found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"keyword": "nothing"}}))
        self.assertEqual((None, "default"), (found["page_key"], found["source_precision"]))
        self.assertIn("not published", found["reason"])
        self.assertEqual("solo", routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo"}}))["page_key"])
        self.assertEqual({"takes_traffic": False, "versions": []}, routes.page_versions(destination, "main", None))

    def test_the_default_cannot_carry_rules(self):
        destination = dest([page("main", {"keyword": ["book"]}), page("solo", {"audience_tag": "solo"})])
        with self.assertRaises(records.ContractError):
            rules.choose_page(destination, click())
        routes, store = saved()
        asked = save_command(pages=[page("main", {"keyword": ["book"]}), page("solo", {"audience_tag": "solo"})])
        result = records.check("result", routes.handle(asked))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("default", result["message"])
        self.assertEqual([], store.find("client-a", "destination"))

    def test_place_and_unknown_sections_are_refused_with_the_reason(self):
        routes, store = saved()
        for bad, expected in (({"place": ["Atlanta"]}, "Aim place in the ad platform"),
                              ({"weather": ["sunny"]}, "is not a rule section")):
            asked = save_command(pages=[page("main"), page("solo", bad)], approved_tags=["solo"])
            result = records.check("result", routes.handle(asked))
            self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), bad)
            self.assertIn(expected, result["message"])
            self.assertTrue(result["recovery_action"])
            self.assertEqual([], store.find("client-a", "destination"))
        self.assertEqual((rules.PLACE_REASON,), tuple(rules.rule_problems({"place": ["Atlanta"]})))
        self.assertIn("place", rules.PLACE_REASON)
        self.assertIn("Convert & Flow", rules.PLACE_REASON)
        planted = dest([page("main"), page("solo", {"place": ["Atlanta"]})])
        with self.assertRaises(records.ContractError):
            rules.choose_page(planted, click())

    def test_a_tampered_click_is_refused_and_a_bad_local_time_never_crashes(self):
        destination = dest([page("main"), page("days", {"days": ["mon"]}), page("hours", {"hours": [9]})])
        routes, _ = saved(destination)
        bad = click()
        bad["labels"]["email"] = "jane@example.com"
        with self.assertRaises(records.ContractError):
            routes.choose_page(destination, bad)
        for local_time in ("2026-02-31T15:00", "2026-13-45T25:99"):
            found = routes.choose_page(destination, click(**{**BASELINE, "local_time": local_time}))
            self.assertEqual(("main", "default"), (found["page_key"], found["source_precision"]), local_time)

    def test_only_a_running_test_of_this_page_splits_it(self):
        destination = dest([page("main"), page("solo", {"audience_tag": "solo"}, versions=two_versions()),
                            page("creators", {"audience_tag": "creators"}, state="draft", versions=two_versions()),
                            page("other", {"keyword": ["book"]}, versions=two_versions())])
        routes, _ = saved(destination)
        running = example("experiment")

        def versions(key, test):
            return records.check_shape("page_versions", routes.page_versions(destination, key, test))
        self.assertEqual({"takes_traffic": True, "versions": ["A", "B"]}, versions("solo", running))
        for state in rules.SPLITTING_STATES:
            self.assertEqual(["A", "B"], versions("solo", dict(running, state=state))["versions"], state)
        for state in ("none", "planned", "switching", "verified", "restored", "unresolved"):
            self.assertEqual(["A"], versions("solo", dict(running, state=state))["versions"], state)
        self.assertEqual(["A"], versions("solo", None)["versions"])
        self.assertEqual(["A"], versions("other", running)["versions"], "a test splits only its own page")
        self.assertEqual(["A"], versions("main", running)["versions"])
        elsewhere = copy.deepcopy(running)
        elsewhere["route"]["page_key"] = "other"
        self.assertEqual(["A"], versions("solo", elsewhere)["versions"], "another page's test never splits solo")
        other_dest = copy.deepcopy(running)
        other_dest["route"]["destination_id"] = "destination-2"
        self.assertEqual(["A"], versions("solo", other_dest)["versions"])
        self.assertEqual({"takes_traffic": False, "versions": []}, versions("creators", running))

    def test_a_page_with_two_versions_of_one_letter_never_splits(self):
        destination = dest([page("main"), page("solo", {"audience_tag": "solo"},
                                               versions=[{"version": "A", "revision": 1, "page_id": "page-1"},
                                                         {"version": "A", "revision": 2, "page_id": "page-2"}])],
                           tags=["solo"])
        routes, _ = saved(destination)
        self.assertEqual({"takes_traffic": True, "versions": ["A"]}, routes.page_versions(destination, "solo", example("experiment")))
        only_b = dest([page("onlyb", versions=[{"version": "B", "revision": 1, "page_id": "page-2"}])], default="onlyb")
        self.assertEqual({"takes_traffic": False, "versions": []}, routes.page_versions(only_b, "onlyb", None))


class TestAudienceTag(unittest.TestCase):
    """F21-A4: only an owner-approved tag is honoured, a matching tag outranks every untagged page, the
    person's own answer replaces a remembered page while an ad or message tag does not, and every link
    is that page's own Convert & Flow address."""

    def destination(self):
        return dest([
            page("main"),
            page("solo", {"audience_tag": "solo"}),
            page("creators", {"audience_tag": "creators"}, state="draft"),
            page("book", {"keyword": ["book"], "device": ["phone"]}),
        ])

    def test_only_an_approved_tag_is_honoured_and_any_other_is_ignored(self):
        destination = self.destination()
        routes, _ = saved(destination)
        for tag in ("nobody", "SOLO", "solo ", "solo%20", "https://elsewhere.example.com", "jane@example.com", "creators"):
            found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": tag}}))
            self.assertEqual(("main", "default"), (found["page_key"], found["source_precision"]), tag)
            self.assertNotIn(tag, found["reason"], "a link's raw value is never repeated back")
        forged = dest([page("main"), page("forged", {"audience_tag": "unapproved"})], tags=["solo"])
        with self.assertRaises(records.ContractError):
            rules.choose_page(forged, click())

    def test_a_matching_tag_outranks_every_page_without_one(self):
        destination = self.destination()
        routes, _ = saved(destination)
        found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo", "keyword": "book"}, "device": "phone"}))
        self.assertEqual(("solo", "ad_set"), (found["page_key"], found["source_precision"]))
        message = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo"}, "link_from": "message"}))
        self.assertEqual(("solo", "known_contact_link"), (message["page_key"], message["source_precision"]))
        for link_from in ("ad", "quiz", "other"):
            found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo"}, "link_from": link_from}))
            self.assertEqual(("solo", "ad_set"), (found["page_key"], found["source_precision"]), link_from)
        # a draft page's tag never outranks the published untagged page that fits
        draft = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "creators", "keyword": "book"}, "device": "phone"}))
        self.assertEqual(("book", "keyword"), (draft["page_key"], draft["source_precision"]))

    def test_among_tagged_pages_the_closest_fit_wins_and_equal_ones_share(self):
        tagged = dest([
            page("main"),
            page("solo", {"audience_tag": "solo"}),
            page("solo-phone", {"audience_tag": "solo", "device": ["phone"]}),
            page("solo-tablet", {"audience_tag": "solo", "device": ["tablet"]}),
            page("solo-a", {"audience_tag": "solo", "days": ["mon"]}),
        ])
        routes, _ = saved(tagged)
        self.assertEqual("solo-phone", routes.choose_page(tagged, click(**{**BASELINE, "labels": {"aud": "solo"}, "device": "phone"}))["page_key"])
        self.assertEqual("solo-tablet", routes.choose_page(tagged, click(**{**BASELINE, "labels": {"aud": "solo"}, "device": "tablet"}))["page_key"])
        for share_key in ("v-1", "v-2", "v-3"):
            found = routes.choose_page(tagged, click(**{**BASELINE, "device": "unknown", "labels": {"aud": "solo"}, "share_key": share_key}))
            self.assertEqual("solo", found["page_key"], "the tag page still outranks main when no device rule fits")
        tied = dest([page("main"), page("solo-a", {"audience_tag": "solo", "device": ["phone"]}),
                     page("solo-b", {"audience_tag": "solo", "device": ["phone"]})])
        routes, _ = saved(tied)
        picks = {routes.choose_page(tied, click(**{**BASELINE, "labels": {"aud": "solo"}, "device": "phone", "share_key": f"v-{n}"}))["page_key"]
                 for n in range(60)}
        self.assertEqual({"solo-a", "solo-b"}, picks)

    def test_own_answer_replaces_a_remembered_page_and_an_ad_or_message_tag_does_not(self):
        destination = self.destination()
        routes, _ = saved(destination)
        own = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo", "pick": "1"}, "link_from": "quiz",
                                                        "remembered_page": "main"}))
        self.assertEqual(("solo", "own_answer"), (own["page_key"], own["source_precision"]))
        self.assertIn("own answer", own["reason"])
        for link_from in ("ad", "message", "other"):
            kept = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo"}, "link_from": link_from,
                                                            "remembered_page": "main"}))
            self.assertEqual(("main", "visit"), (kept["page_key"], kept["source_precision"]), link_from)
        from_ad = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "solo", "pick": "1"}, "link_from": "ad",
                                                           "remembered_page": "main"}))
        self.assertEqual("solo", from_ad["page_key"], "pick=1 is the person's own answer whichever link brought it")

    def test_an_unapproved_or_missing_own_answer_keeps_the_remembered_page(self):
        destination = self.destination()
        routes, _ = saved(destination)
        for labels in ({"aud": "nobody", "pick": "1"}, {"pick": "1"}, {"aud": "solo ", "pick": "1"}):
            kept = routes.choose_page(destination, click(**{**BASELINE, "labels": labels, "link_from": "quiz", "remembered_page": "main"}))
            self.assertEqual(("main", "visit"), (kept["page_key"], kept["source_precision"]), labels)
        # creators is approved, but only a draft page carries it: the own answer replaces the remembered page, and no page takes it
        gone = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "creators", "pick": "1"}, "link_from": "quiz",
                                                         "remembered_page": "main"}))
        self.assertEqual(("main", "default"), (gone["page_key"], gone["source_precision"]))
        # the own answer bypasses the remembered page but the rules still apply: a live page that fits better is chosen
        other = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "creators", "pick": "1", "keyword": "book"},
                                                          "device": "phone", "link_from": "quiz", "remembered_page": "main"}))
        self.assertEqual(("book", "keyword"), (other["page_key"], other["source_precision"]))

    def test_every_link_is_that_pages_own_address_for_every_place(self):
        destination = self.destination()
        routes, _ = saved(destination)
        links = routes.links("client-a", "run-a")
        by_key = {p["page_key"]: p for p in destination["pages"]}
        with_address = [k for k, p in by_key.items() if p["address"]]
        self.assertEqual(sorted((k, place) for k in with_address for place in rules.PLACES),
                         sorted((l["page_key"], l["place"]) for l in links))
        self.assertEqual(len(links), len(with_address) * len(rules.PLACES))
        for link in links:
            records.check_shape("link", link)
            own = urlsplit(by_key[link["page_key"]]["address"])
            got = urlsplit(link["address"])
            self.assertEqual((own.scheme, own.netloc, own.path), (got.scheme, got.netloc, got.path), "the page's own address only")
            tag = by_key[link["page_key"]]["rules"].get("audience_tag")
            self.assertEqual(tag, link["audience_tag"])
            self.assertEqual([("aud", tag)] if tag else [], parse_qsl(got.query, keep_blank_values=True))
            self.assertEqual(("https", ""), (got.scheme, got.fragment))

    def test_a_page_without_a_tag_gets_no_tag_and_an_address_keeps_its_query_and_fragment(self):
        destination = dest([
            page("main", address="https://www.example.com/class?utm_source=bio#top"),
            page("solo", {"audience_tag": "solo"}, address="https://www.example.com/solo?utm=1#hero"),
            page("plain", {"keyword": ["book"]}, address="https://www.example.com/book#form"),
        ])
        routes, _ = saved(destination)
        links = routes.links("client-a", "run-a")
        solo = [l for l in links if l["page_key"] == "solo"]
        self.assertTrue(solo)
        for link in solo:
            self.assertEqual("https://www.example.com/solo?utm=1&aud=solo#hero", link["address"])
        for link in links:
            if link["page_key"] != "solo":
                self.assertIsNone(link["audience_tag"])
                self.assertEqual(address_of(destination, link["page_key"]), link["address"])

    def test_links_are_scoped_to_client_and_run_and_need_a_client(self):
        routes, _ = saved(self.destination())
        self.assertIsNone(routes.links("client-b", "run-a"))
        self.assertIsNone(routes.links("client-a", "run-b"))
        for blank in ("", None, "  "):
            with self.assertRaises(NoClient):
                routes.links(blank, "run-a")


class TestLinksSafety(unittest.TestCase):
    """F21-A2: no open redirect, no fabricated creative identity and no use of personal details in links."""

    def test_a_link_can_only_be_a_stored_pages_own_https_address(self):
        destination = dest([page("main"), page("solo", {"audience_tag": "solo"}, address="https://www.example.com/solo")])
        routes, _ = saved(destination)
        for link in routes.links("client-a", "run-a"):
            got = urlsplit(link["address"])
            self.assertEqual("https", got.scheme)
            self.assertEqual("www.example.com", got.netloc)
            self.assertEqual("/solo" if link["page_key"] == "solo" else "/main", got.path)
            self.assertEqual({"aud"} if link["audience_tag"] else set(), {key for key, _ in parse_qsl(got.query)})
        for address in ("http://www.example.com/solo", "javascript:alert(1)", "//evil.example/x", "https://user@evil.example/x"):
            asked = save_command(target_id="destination-2", pages=[page("main", address=address)])
            with self.assertRaises(records.ContractError, msg=address):
                routes.handle(asked)
        with self.assertRaises(records.ContractError):
            rules.links_for(dest([page("main", address="http://www.example.com/x")]))

    def test_nothing_a_visitor_sends_becomes_an_address_or_a_page(self):
        destination = dest([page("main"), page("solo", {"audience_tag": "solo"})])
        routes, _ = saved(destination)
        found = routes.choose_page(destination, click(**{**BASELINE, "labels": {"aud": "https://evil.example/steal",
                                                                              "keyword": "https://evil.example"}}))
        self.assertEqual({"page_key", "source_precision", "reason"}, set(found))
        self.assertEqual(("main", "default"), (found["page_key"], found["source_precision"]))
        self.assertNotIn("evil.example", repr(found))
        resolved = routes.resolve("client-a", "run-a", {"aud": "https://evil.example/steal", "pick": "1"})
        self.assertEqual({"promise_id", "destination_id", "source_precision", "link_version"}, set(resolved))
        self.assertEqual(("destination-1", "default"), (resolved["destination_id"], resolved["source_precision"]))
        self.assertNotIn("evil.example", repr(resolved))

    def test_no_personal_detail_or_unlisted_label_reaches_a_click_or_a_link(self):
        destination = dest([page("main"), page("solo", {"audience_tag": "solo"})])
        routes, _ = saved(destination)
        for labels in ({"aud": "solo", "email": "jane@example.com"}, {"aud": "solo", "name": "Jane Doe"}, {"phone": "555"}):
            with self.assertRaises(records.ContractError):
                routes.choose_page(destination, click(**{**BASELINE, "labels": labels}))
        for link in routes.links("client-a", "run-a"):
            self.assertNotIn("@", link["address"])
            self.assertEqual({"page_key", "audience_tag", "place", "address"}, set(link))
        self.assertNotIn("@", repr(routes.links("client-a", "run-a")))

    def test_no_fabricated_creative_or_promise_identity(self):
        routes, store = saved(dest([page("main"), page("solo", {"audience_tag": "solo"})]))
        links = routes.links("client-a", "run-a")
        for link in links:
            self.assertIn(link["place"], rules.PLACES)
            self.assertNotIn("ad", {key for key, _ in parse_qsl(urlsplit(link["address"]).query)}, "no link claims an ad or creative")
        bare, _ = saved(dest([], default=None))
        unknown = bare.resolve("client-a", "run-a", {"ad": "made-up-ad", "keyword": "made-up"})
        self.assertIsNone(unknown["promise_id"])
        self.assertIsNone(unknown["destination_id"])
        self.assertEqual("unknown", unknown["source_precision"])
        saved_ids = {d["destination_id"] for d in store.find("client-a", "destination")}
        self.assertEqual({"destination-1"}, saved_ids)

    def test_a_tag_is_not_made_up_for_a_link(self):
        routes, store = saved()
        asked = save_command(approved_tags=["solo"],
                             pages=[page("main"), page("solo", {"audience_tag": "solo"}),
                                    page("ghost", {"audience_tag": "not-approved"})])
        result = records.check("result", routes.handle(asked))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("not-approved", result["message"])
        self.assertIn("not one the owner approved", result["message"])
        self.assertEqual([], store.find("client-a", "destination"))


class TestSave(unittest.TestCase):
    """destination.save through the Routes module: the one writer of the Destination record."""

    def test_a_new_destination_is_saved_at_revision_one_with_its_links(self):
        routes, store = saved()
        asked = save_command()
        result = records.check("result", routes.handle(copy.deepcopy(asked)))
        self.assertEqual("done", result["state"], result["message"])
        self.assertIsNone(result["prior_version"])
        self.assertEqual(1, result["observed_version"])
        self.assertEqual(asked["request_key"], result["request_key"])
        self.assertEqual([{"kind": "destination", "id": "destination-1", "revision": 1}], result["object_refs"])
        details = result["details"]
        self.assertEqual(("destination-1", 1), (details["destination_id"], details["revision"]))
        record = store.get("client-a", "destination", "destination-1")
        self.assertEqual(("client-a", "workspace-a", "location-a", "run-a"), tuple(record[k] for k in records.SCOPE))
        self.assertEqual(("promise-1", 1, 1, "ad_set"),
                         (record["promise_id"], record["revision"], record["link_version"], record["source_precision"]))
        self.assertEqual({"target": {"kind": "page", "ref": "page-0"}, "approval_id": None}, record["approved_default"])
        self.assertEqual(["solo"], record["approved_tags"])
        self.assertEqual(details["links"], routes.links("client-a", "run-a"))
        self.assertEqual(routes.links("client-a", "run-a"), rules.links_for(record))
        self.assertTrue(any(l["audience_tag"] == "solo" and l["address"].endswith("?aud=solo") for l in details["links"]))

    def test_the_next_save_is_the_next_revision_and_a_stale_one_is_refused(self):
        routes, store = saved()
        self.assertEqual("done", routes.handle(save_command())["state"])
        second = routes.handle(save_command(expected_revision=1, command_id="command-2", request_key="request-2",
                                            promise_id="promise-9"))
        self.assertEqual(("done", 2, 1), (second["state"], second["observed_version"], second["prior_version"]))
        self.assertEqual(2, store.get("client-a", "destination", "destination-1")["link_version"])
        self.assertEqual("promise-9", store.get("client-a", "destination", "destination-1")["promise_id"])
        stale = records.check("result", routes.handle(save_command(expected_revision=1, command_id="command-3", request_key="request-3")))
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff", 1, 2),
                         (stale["state"], stale["failure_code"], stale["retry"], stale["prior_version"], stale["observed_version"]))
        self.assertEqual("promise-9", store.get("client-a", "destination", "destination-1")["promise_id"], "nothing was written")
        fresh = routes.handle(save_command(expected_revision=2, command_id="command-4", request_key="request-4"))
        self.assertEqual(("done", 3), (fresh["state"], fresh["observed_version"]))
        early = records.check("result", routes.handle(save_command(target_id="destination-new", expected_revision=2,
                                                                    command_id="command-5", request_key="request-5")))
        self.assertEqual(("refused", "stale_revision", 2, 0),
                         (early["state"], early["failure_code"], early["prior_version"], early["observed_version"]))
        self.assertIsNone(store.get("client-a", "destination", "destination-new"))

    def test_a_saved_destination_carries_the_precision_of_its_pages(self):
        routes, store = saved()
        cases = (
            ([page("main"), page("solo", {"audience_tag": "solo"})], "ad_set"),
            ([page("main"), page("book", {"keyword": ["book"]})], "keyword"),
            ([page("main"), page("ad", {"ad": ["ad-1"]})], "ad"),
            ([page("main"), page("camp", {"campaign": ["c-1"]})], "campaign"),
            ([page("main"), page("phone", {"device": ["phone"]})], "visit"),
            ([page("main")], "default"),
        )
        for n, (pages, precision) in enumerate(cases):
            asked = save_command(target_id=f"destination-{n + 10}", pages=pages, default_page_key="main",
                                 approved_tags=["solo"], command_id=f"command-{n}", request_key=f"request-{n}")
            result = routes.handle(asked)
            self.assertEqual("done", result["state"], result["message"])
            self.assertEqual(precision, store.get("client-a", "destination", f"destination-{n + 10}")["source_precision"], pages)
        empty = save_command(target_id="destination-empty", pages=[], default_page_key=None,
                             approved_tags=[], command_id="command-e", request_key="request-e")
        self.assertEqual("done", routes.handle(empty)["state"])
        record = store.get("client-a", "destination", "destination-empty")
        self.assertEqual("default", record["source_precision"])
        self.assertEqual([], rules.links_for(record))

    def test_a_page_with_two_versions_of_the_same_letter_is_refused(self):
        routes, store = saved()
        for versions in ([{"version": "A", "revision": 1, "page_id": None}, {"version": "A", "revision": 2, "page_id": None}],
                         [{"version": "B", "revision": 1, "page_id": None}],
                         [{"version": "B", "revision": 1, "page_id": None}, {"version": "A", "revision": 1, "page_id": None}]):
            asked = save_command(pages=[page("main"), page("solo", {"audience_tag": "solo"}, versions=versions)])
            result = records.check("result", routes.handle(asked))
            self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), versions)
            self.assertIn("version", result["message"])
            self.assertEqual([], store.find("client-a", "destination"))

    def test_bad_pages_are_refused_with_their_reason_and_nothing_is_written(self):
        routes, store = saved()
        result = records.check("result", routes.handle(save_command(pages=[page("main"), page("main")])))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("twice", result["message"])
        for pages, changes, expected in (
                ([page("main", {"keyword": ["book"]}), page("solo", {"audience_tag": "solo"})], {}, "default"),
                ([page("main"), page("solo", {"audience_tag": "solo"})], {"default_page_key": "nowhere"}, "default"),
                ([page("main"), page("solo", {"audience_tag": "solo"})], {"default_page_key": None}, "default"),
                ([page("main"), page("solo", {"audience_tag": "solo"})], {"approved_tags": ["other"]}, "approved")):
            result = records.check("result", routes.handle(save_command(pages=pages, **changes)))
            self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), changes)
            self.assertIn(expected, result["message"], changes)
            self.assertTrue(result["recovery_action"])
        self.assertEqual([], store.find("client-a", "destination"))

    def test_the_id_and_target_must_agree_and_a_destination_belongs_to_its_run(self):
        routes, store = saved()
        wrong_kind = save_command()
        wrong_kind["target"] = {"kind": "campaign", "id": "destination-1"}
        self.assertEqual("refused", routes.handle(wrong_kind)["state"])
        self.assertEqual("refused", routes.handle(save_command(destination_id="destination-9"))["state"])
        self.assertEqual("done", routes.handle(save_command())["state"])
        again = routes.handle(save_command(destination_id="destination-1", expected_revision=1,
                                           command_id="command-6", request_key="request-6"))
        self.assertEqual(("done", 2), (again["state"], again["observed_version"]))
        other_run = save_command(expected_revision=0, command_id="command-8", request_key="request-8")
        other_run["run_id"] = "run-b"
        result = records.check("result", routes.handle(other_run))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("another campaign", result["message"])
        self.assertEqual("run-a", store.get("client-a", "destination", "destination-1")["run_id"])

    def test_two_clients_may_each_save_their_own_destination_of_one_id(self):
        routes, store = saved()
        self.assertEqual("done", routes.handle(save_command())["state"])
        theirs = save_command(command_id="command-2", request_key="request-2", promise_id="promise-b")
        theirs["client_id"] = "client-b"
        self.assertEqual("done", routes.handle(theirs)["state"])
        self.assertEqual("promise-1", store.get("client-a", "destination", "destination-1")["promise_id"])
        self.assertEqual("promise-b", store.get("client-b", "destination", "destination-1")["promise_id"])
        self.assertEqual("promise-1", routes.resolve("client-a", "run-a", {"aud": "solo"})["promise_id"])
        self.assertEqual("promise-b", routes.resolve("client-b", "run-a", {"aud": "solo"})["promise_id"])
        self.assertIsNone(routes.resolve("client-b", "run-c", {"aud": "solo"})["promise_id"])

    def test_an_unknown_action_is_refused_as_unsupported(self):
        routes, _ = saved()
        result = records.check("result", routes.handle(contract_tests.command("page.build")))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])


if __name__ == "__main__":
    unittest.main()
