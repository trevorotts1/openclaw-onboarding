"""F43-A1, A2, A3, A4: the saved chooser script run by Node agrees with F21's rule on every path."""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import support  # noqa: E402
from ufa.campaign.routes import rules  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.experiments.assignment import chooser  # noqa: E402
from ufa.experiments.assignment.chooser import Chooser  # noqa: E402

BASE = "https://www.example.com/main"


def href(query="", *, base=BASE, fragment=""):
    text = base
    if query:
        text += "?" + query
    if fragment:
        text += "#" + fragment
    return text


def rich_dest():
    return support.dest([
        support.page("main"),
        support.page("solo", {"audience_tag": "solo"}),
        support.page("creators", {"audience_tag": "creators"}),
        support.page("book", {"keyword": ["book"]}),
        support.page("phone", {"device": ["phone"]}),
        support.page("tablet", {"device": ["tablet"]}),
        support.page("dates", {"dates": {"from": "2026-12-01", "to": "2026-12-15"}}),
        support.page("mon", {"days": ["mon"]}),
        support.page("hours", {"hours": [9, 10]}),
        support.page("group", {"ad_group": ["grp-1"]}),
        support.page("camp", {"campaign": ["camp-1"]}),
        support.page("adpage", {"ad": ["ad-1"]}),
        support.page("bookphone", {"keyword": ["book"], "device": ["phone"]}),
        support.page("draft", {"keyword": ["secretword"]}, state="draft"),
        support.page("retired", {"keyword": ["old"]}, state="retired"),
    ], tags=("solo", "creators"))


def overlap_dest():
    return support.dest([
        support.page("main"),
        support.page("alpha", {"keyword": ["share"]}),
        support.page("beta", {"keyword": ["share"]}),
    ])


def tagged_overlap_dest():
    return support.dest([
        support.page("main"),
        support.page("solo-a", {"audience_tag": "solo", "device": ["phone"]}),
        support.page("solo-b", {"audience_tag": "solo", "device": ["phone"]}),
    ])


class ChooserCase(unittest.TestCase):
    def check(self, destination, url, *, user_agent=support.DESKTOP, local_time="2027-01-05T15:00", stored=None,
              share_key="visit-1", storage_disabled=False, storage_getter_throws=False, crypto_disabled=False,
              expect=None, link_from="ad"):
        """Run the saved script by Node for one click and prove it agrees with F21's rule."""
        script = Chooser().script(destination)
        storage = {}
        if stored is not None and not (storage_disabled or storage_getter_throws):
            storage[chooser.STORAGE_KEY] = stored
        if share_key is not None and not (storage_disabled or storage_getter_throws):
            storage[chooser.SHARE_KEY] = share_key
        out = support.run_chooser(script, href=url, user_agent=user_agent, local_time=local_time, storage=storage,
                                  storage_disabled=storage_disabled, storage_getter_throws=storage_getter_throws,
                                  crypto_disabled=crypto_disabled)
        self.assertIsNone(out["thrown"], out["thrown"])
        result = out["result"]
        self.assertIsNotNone(result)
        self.assertIn(result["status"], ("sent", "stay"), result)
        self.assertEqual([], out["network_calls"])
        usable_storage = not (storage_disabled or storage_getter_throws)
        used_share = share_key if usable_storage else result["share_key"]
        self.assertTrue(used_share)
        remembered_page = support.page_for_tag(destination, stored) if usable_storage else None
        expected = support.engine_choice(destination, href=url, user_agent=user_agent, local_time=local_time,
                                         remembered_page=remembered_page, share_key=used_share, link_from=link_from)
        chosen = expected["page_key"]
        if expect is not None:
            self.assertEqual(expect, chosen, f"{url} {user_agent}")
        self.assertEqual(chosen, result["chosen_page_key"], f"engine {chosen!r} vs script {result['chosen_page_key']!r} for {url}")
        default_live = support.live_default_key(destination)
        if chosen is None or chosen == default_live:
            self.assertEqual("stay", result["status"])
            self.assertIsNone(out["navigated_to"])
            self.assertEqual("", out["visibility"])
            if usable_storage:
                self.assertNotIn(chooser.STORAGE_KEY, out["storage"])
        else:
            nav = out["navigated_to"]
            self.assertEqual("sent", result["status"])
            self.assertTrue(nav, f"no navigation for chosen {chosen} on {url}")
            self.assertEqual(nav, result["navigate_to"])
            self.assertEqual(chosen, support.page_for_base(destination, nav))
            self.assertEqual(urlsplit(chooser.main_address(destination)).hostname, urlsplit(nav).hostname,
                             "the main page and the chosen page share one domain")
            target_page = next(p for p in destination["pages"] if p["page_key"] == chosen)
            self.assertEqual(support.base_of(target_page["address"]), support.base_of(nav))
            target_items = support.raw_query_items(nav)
            for item in support.raw_query_items(url):
                self.assertIn(item, target_items, f"label {item!r} was not carried across unchanged")
            incoming_fragment = urlsplit(url).fragment
            if incoming_fragment:
                self.assertEqual(incoming_fragment, urlsplit(nav).fragment)
            self.assertEqual(urlsplit(url).hostname, urlsplit(nav).hostname)
            if usable_storage:
                tag = support.page_tag(destination, chosen)
                if tag:
                    self.assertEqual(tag, out["storage"].get(chooser.STORAGE_KEY), "remembered as the tag alone")
                    self.assertEqual(tag, result["remembered_tag"])
                else:
                    self.assertNotIn(chooser.STORAGE_KEY, out["storage"])
                    self.assertIsNone(result["remembered_tag"])
        self.assertLessEqual(max(out["timers"] or [0]), 2000, "the page is kept blank for a fixed short time at most")
        return out


class TestEveryPathAgrees(ChooserCase):
    """F43-A4: every path played through F21's rule and through the saved script run by Node."""

    def test_tagged_ad_click_search_click_own_answer_and_no_tag_agree(self):
        destination = rich_dest()
        cases = [
            (href("aud=solo"), "solo"),
            (href("aud=creators"), "creators"),
            (href("keyword=book"), "book"),
            (href("aud=solo&pick=1"), "solo"),
            (href("aud=solo&keyword=book"), "solo"),
            (href("aud=nobody"), "main"),
            (href("aud=nobody&pick=1"), "main"),
            (href("look"), "main"),
            (href(""), "main"),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                self.check(destination, url, expect=expected)

    def test_every_rule_section_path_agrees(self):
        destination = rich_dest()
        cases = [
            (href("", fragment="top"), support.DESKTOP, "2027-01-05T15:00", "main"),
            (href(""), support.PHONE, "2027-01-05T15:00", "phone"),
            (href(""), support.TABLET, "2027-01-05T15:00", "tablet"),
            (href(""), support.DESKTOP, "2026-12-10T15:00", "dates"),
            (href(""), support.DESKTOP, "2026-12-21T15:00", "mon"),
            (href(""), support.DESKTOP, "2027-01-05T09:30", "hours"),
            (href("keyword=book"), support.PHONE, "2027-01-05T15:00", "bookphone"),
            (href("keyword=book"), support.DESKTOP, "2027-01-05T15:00", "book"),
            (href("keyword=other"), support.DESKTOP, "2027-01-05T15:00", "main"),
            (href("ad_group=grp-1"), support.DESKTOP, "2027-01-05T15:00", "group"),
            (href("campaign=camp-1"), support.DESKTOP, "2027-01-05T15:00", "camp"),
            (href("ad=ad-1"), support.DESKTOP, "2027-01-05T15:00", "adpage"),
            (href("keyword=secretword"), support.DESKTOP, "2027-01-05T15:00", "main"),
            (href("keyword=old"), support.DESKTOP, "2027-01-05T15:00", "main"),
        ]
        for url, agent, when, expected in cases:
            with self.subTest(url=url, agent=agent, when=when):
                self.check(destination, url, user_agent=agent, local_time=when, expect=expected)

    def test_device_bucket_from_the_browser_matches_the_visit_rule(self):
        destination = support.dest([
            support.page("main"),
            support.page("phone", {"device": ["phone"]}),
            support.page("tablet", {"device": ["tablet"]}),
            support.page("desktop", {"device": ["desktop"]}),
        ])
        for agent, expected in ((support.PHONE, "phone"), (support.TABLET, "tablet"),
                                (support.ANDROID_TABLET, "tablet"), (support.DESKTOP, "desktop"),
                                (support.REVIEWER_DESKTOP, "desktop"), (support.UNKNOWN_AGENT, "main")):
            with self.subTest(agent=agent):
                self.check(destination, href(""), user_agent=agent, expect=expected)

    def test_overlapping_audiences_share_evenly_by_visit_key_and_agree(self):
        destination = overlap_dest()
        picks = []
        for number in range(24):
            url = href("keyword=share")
            share_key = f"visit-{number}"
            expected = support.engine_choice(destination, href=url, share_key=share_key)["page_key"]
            out = self.check(destination, url, share_key=share_key, expect=expected)
            picks.append(out["result"]["chosen_page_key"])
        self.assertEqual({"alpha", "beta"}, set(picks), "both equal fits take a share of the traffic")
        self.assertLess(abs(picks.count("alpha") - picks.count("beta")), 16)
        again = self.check(destination, href("keyword=share"), share_key="visit-7")
        self.assertEqual(picks[7], again["result"]["chosen_page_key"], "the same visit key gets the same page")

    def test_overlapping_tagged_pages_share_and_agree(self):
        destination = tagged_overlap_dest()
        picks = set()
        for number in range(16):
            url = href("aud=solo")
            out = self.check(destination, url, user_agent=support.PHONE, share_key=f"visit-{number}")
            picks.add(out["result"]["chosen_page_key"])
        self.assertEqual({"solo-a", "solo-b"}, picks)

    def test_returning_visitor_keeps_the_page_first_shown_and_own_answer_replaces_it(self):
        destination = support.dest([
            support.page("main"),
            support.page("solo", {"audience_tag": "solo"}),
            support.page("creators", {"audience_tag": "creators"}),
            support.page("book", {"keyword": ["book"]}),
        ])
        first = self.check(destination, href("aud=solo"), expect="solo")
        self.assertEqual("solo", first["storage"].get(chooser.STORAGE_KEY))
        # a tag from an ad link does not replace the remembered page
        ad_again = self.check(destination, href("aud=creators"), stored="solo", expect="solo")
        self.assertEqual("solo", ad_again["storage"].get(chooser.STORAGE_KEY))
        # a keyword link does not replace the remembered page either
        self.check(destination, href("keyword=book"), stored="solo", expect="solo")
        # the person's own answer replaces the remembered page
        own = self.check(destination, href("aud=creators&pick=1"), stored="solo", expect="creators")
        self.assertEqual("creators", own["storage"].get(chooser.STORAGE_KEY))
        # unapproved own answer keeps the remembered page
        kept = self.check(destination, href("aud=nobody&pick=1"), stored="solo", expect="solo")
        self.assertEqual("solo", kept["storage"].get(chooser.STORAGE_KEY))
        # a remembered page that has gone away is ignored, and the untagged page chosen is not remembered
        gone = self.check(destination, href("keyword=book"), stored="retired-tag", expect="book")
        self.assertNotIn(chooser.STORAGE_KEY, gone["storage"])
        # a remembered tag whose page is now draft is ignored
        draft_dest = support.dest([
            support.page("main"), support.page("solo", {"audience_tag": "solo"}),
            support.page("creators", {"audience_tag": "creators"}, state="draft"),
        ])
        self.check(draft_dest, href("aud=solo"), stored="creators", expect="solo")


class TestA1InspectionCases(ChooserCase):
    """F43-A1: missing signal, disabled storage, overlapping audiences, split URL restrictions, default content."""

    def test_missing_signal_leaves_the_visitor_on_the_main_page(self):
        destination = rich_dest()
        for url in (href(""), href("look"), href("aud="), href("keyword="), "https://www.example.com/main",
                    href("aud=nobody&keyword=other")):
            with self.subTest(url=url):
                out = self.check(destination, url, expect="main")
                self.assertIsNone(out["navigated_to"])
                self.assertEqual("stay", out["result"]["status"])

    def test_disabled_or_unreadable_storage_never_stops_the_chooser(self):
        destination = rich_dest()
        for mode in ({"storage_disabled": True}, {"storage_getter_throws": True}):
            with self.subTest(mode=mode):
                tagged = self.check(destination, href("aud=solo"), **mode, expect="solo")
                self.assertEqual("sent", tagged["result"]["status"])
                overlap = self.check(overlap_dest(), href("keyword=share"), **mode)
                self.assertIn(overlap["result"]["chosen_page_key"], ("alpha", "beta"))
                self.assertEqual(1, len(overlap["replace_calls"]))
        # with storage off and the crypto source off too, a share key is still made from Math.random
        overlap = self.check(overlap_dest(), href("keyword=share"), storage_disabled=True, crypto_disabled=True)
        self.assertTrue(overlap["result"]["share_key"])
        self.assertIn(overlap["result"]["chosen_page_key"], ("alpha", "beta"))

    def test_overlapping_audiences_share_traffic_the_same_way_every_time(self):
        destination = overlap_dest()
        first = self.check(destination, href("keyword=share"), share_key="visit-9")
        again = self.check(destination, href("keyword=share"), share_key="visit-9")
        self.assertEqual(first["navigated_to"], again["navigated_to"])
        self.assertIn(first["result"]["chosen_page_key"], ("alpha", "beta"))

    def test_split_url_restrictions_send_only_to_the_pages_own_address(self):
        versions = [{"version": "A", "revision": 1, "page_id": "page-1"}, {"version": "B", "revision": 1, "page_id": "page-2"}]
        destination = support.dest([
            support.page("main", versions=versions),
            support.page("solo", {"audience_tag": "solo"}, versions=versions),
        ])
        running_solo = support.example("experiment")
        running_main = copy.deepcopy(running_solo)
        running_main["route"]["page_key"] = "main"
        self.assertEqual({"takes_traffic": True, "versions": ["A", "B"]},
                         rules.page_versions(destination, "solo", running_solo))
        self.assertEqual({"takes_traffic": True, "versions": ["A", "B"]},
                         rules.page_versions(destination, "main", running_main))
        script_a = Chooser().script(destination)
        self.assertEqual(script_a, Chooser().script(destination), "one fixed script for the main page and both its versions")
        out = self.check(destination, href("aud=solo"), expect="solo")
        nav = out["navigated_to"]
        self.assertEqual("https://www.example.com/solo?aud=solo", nav)
        self.assertNotIn("variant", nav.lower())
        self.assertNotIn("version", nav.lower())
        self.assertNotIn("split", nav.lower())
        # a value that looks like an address stays a label and never becomes the host or path
        planted = self.check(destination, href("aud=solo&keyword=https://evil.example/steal"), expect="solo")
        self.assertEqual("www.example.com", urlsplit(planted["navigated_to"]).hostname)
        self.assertEqual("/solo", urlsplit(planted["navigated_to"]).path)
        self.assertIn("keyword=https://evil.example/steal", support.raw_query_items(planted["navigated_to"]))

    def test_default_content_is_the_main_page_when_nothing_fits_or_the_default_is_not_published(self):
        destination = rich_dest()
        out = self.check(destination, href("aud=nobody"), expect="main")
        self.assertIsNone(out["navigated_to"])
        self.assertEqual("", out["visibility"])
        self.assertEqual("main", out["attributes"].get("data-ufa-choice"))
        draft_default = support.dest([
            support.page("main", state="draft"),
            support.page("solo", {"audience_tag": "solo"}),
        ])
        for url, expected in ((href("aud=nobody"), None), (href("aud=solo"), "solo")):
            out = self.check(draft_default, url, expect=expected)
            if expected is None:
                self.assertIsNone(out["navigated_to"])
                self.assertEqual("stay", out["result"]["status"])


class TestLabelsAndSafety(ChooserCase):
    def test_every_label_is_carried_across_unchanged_and_never_becomes_an_address_or_storage(self):
        destination = support.dest([
            support.page("main"),
            support.page("solo", {"audience_tag": "solo"}, address="https://www.example.com/solo?utm=own#hero"),
            support.page("book", {"keyword": ["book writing"]}),
        ])
        url = href("aud=solo&utm_source=bio&fbclid=abc123&email=jane%40example.com&keyword=book+writing&flag")
        out = self.check(destination, url, expect="solo")
        self.assertEqual(
            "https://www.example.com/solo?utm=own&aud=solo&utm_source=bio&fbclid=abc123&email=jane%40example.com&keyword=book+writing&flag#hero",
            out["navigated_to"])
        for value in out["storage"].values():
            self.assertNotIn("jane", value)
            self.assertNotIn("@", value)
        self.assertEqual("solo", out["storage"].get(chooser.STORAGE_KEY))
        # a different share key is the only stored extra value, and it is an opaque reference
        self.assertRegex(out["storage"].get(chooser.SHARE_KEY), r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")

    def test_the_script_makes_no_outside_call_and_never_starts_a_child(self):
        destination = rich_dest()
        for url in (href("aud=solo"), href("keyword=book"), href(""), href("aud=nobody")):
            with self.subTest(url=url):
                out = self.check(destination, url)
                self.assertEqual([], out["network_calls"])
        self.assertEqual([], support.run_chooser(Chooser().script(destination), href=href("aud=solo"))["network_calls"])

    def test_cannot_run_leaves_the_visitor_on_the_main_page_visible(self):
        destination = rich_dest()
        script = Chooser().script(destination)
        for url in ("https://other.example.com/main?aud=solo", "not a url", ""):
            with self.subTest(url=url):
                out = support.run_chooser(script, href=url, storage={"kept": "yes"})
                self.assertEqual("cannot_run", out["result"]["status"])
                self.assertIsNone(out["navigated_to"])
                self.assertEqual("", out["visibility"])
                self.assertEqual("", out["attributes"].get("data-ufa-choice"))
                self.assertEqual({"kept": "yes"}, out["storage"])
        raw_template = (ENGINE / "pages" / "chooser" / "chooser.template.html").read_text(encoding="utf-8")
        unrendered = support.run_chooser(raw_template, href=href("aud=solo"))
        self.assertEqual("cannot_run", unrendered["result"]["status"])
        self.assertIsNone(unrendered["navigated_to"])
        self.assertEqual("", unrendered["visibility"])

    def test_the_page_is_kept_blank_for_a_fixed_short_time_at_most_then_shown(self):
        destination = rich_dest()
        stay = support.run_chooser(Chooser().script(destination), href=href(""))
        self.assertEqual("stay", stay["result"]["status"])
        self.assertEqual("", stay["visibility"])
        self.assertEqual(1, len(stay["timers"]))
        self.assertGreater(stay["timers"][0], 0)
        self.assertLessEqual(stay["timers"][0], 2000)
        sent = support.run_chooser(Chooser().script(destination), href=href("aud=solo"))
        self.assertEqual("sent", sent["result"]["status"])
        self.assertEqual("hidden", sent["visibility"], "the main page stays blank while the visitor is sent on")
        self.assertEqual(1, len(sent["timers"]))
        self.assertLessEqual(sent["timers"][0], 2000)
        flushed = support.run_chooser(Chooser().script(destination), href=href("aud=solo"), flush_timer=True)
        self.assertEqual("", flushed["visibility"], "the fail-safe shows the page when the time is up")


class TestReviewerAndRetry(ChooserCase):
    def test_no_different_reviewer_experience(self):
        destination = support.dest([
            support.page("main"),
            support.page("solo", {"audience_tag": "solo"}),
            support.page("book", {"keyword": ["book"]}),
        ])
        for url, expected in ((href("aud=solo"), "solo"), (href("keyword=book"), "book"), (href(""), "main")):
            human = self.check(destination, url, user_agent=support.DESKTOP, expect=expected)
            for agent in (support.REVIEWER_DESKTOP, "facebookexternalhit/1.1", "Googlebot/2.1"):
                with self.subTest(url=url, agent=agent):
                    other = self.check(destination, url, user_agent=agent, expect=expected)
                    self.assertEqual(human["navigated_to"], other["navigated_to"])
        # review-looking labels are ordinary labels: carried across, never changing the choice
        plain = self.check(destination, href("aud=solo"), expect="solo")
        planted = self.check(destination, href("aud=solo&review=1&preview=1&fbclid=x"), expect="solo")
        self.assertEqual(plain["result"]["chosen_page_key"], planted["result"]["chosen_page_key"])
        for item in ("review=1", "preview=1", "fbclid=x"):
            self.assertIn(item, support.raw_query_items(planted["navigated_to"]))

    def test_a_retry_keeps_the_same_page_and_no_exposure_is_reassigned(self):
        destination = overlap_dest()
        first = support.run_chooser(Chooser().script(destination), href=href("keyword=share"),
                                    storage={chooser.SHARE_KEY: "visit-42"})
        self.assertEqual("sent", first["result"]["status"])
        chosen = first["result"]["chosen_page_key"]
        # a retry is a new page load with the same browser storage
        retry = support.run_chooser(Chooser().script(destination), href=href("keyword=share"), storage=first["storage"])
        self.assertEqual(chosen, retry["result"]["chosen_page_key"])
        self.assertEqual(first["navigated_to"], retry["navigated_to"])
        self.assertEqual(first["storage"], retry["storage"])
        # with a unique tag, the retry is kept by the remembered tag alone
        tagged = support.dest([
            support.page("main"), support.page("solo", {"audience_tag": "solo"}),
        ])
        once = self.check(tagged, href("aud=solo"), expect="solo")
        twice = self.check(tagged, href("aud=solo"), stored=once["storage"][chooser.STORAGE_KEY], expect="solo")
        self.assertEqual(once["navigated_to"], twice["navigated_to"])
        self.assertEqual("solo", twice["storage"].get(chooser.STORAGE_KEY))


class TestShaIsTheStandardOne(unittest.TestCase):
    """F43FU1: the template's own SHA-256, run by Node, gives the same answer as Python's hashlib."""

    TEMPLATE = chooser.TEMPLATE.read_text(encoding="utf-8")

    def by_node(self, code, values):
        """`code` defines answer(value); the answers for `values`, in order."""
        code += '\nprocess.stdout.write(JSON.stringify(JSON.parse(require("fs").readFileSync(0, "utf8")).map(answer)));'
        done = subprocess.run([support.NODE, "-e", code], input=json.dumps(values), capture_output=True, text=True, timeout=60)
        self.assertEqual(0, done.returncode, done.stderr)
        return json.loads(done.stdout)

    def test_the_shared_traffic_inputs_and_an_input_of_no_bits_hash_as_python_does(self):
        texts = [""]
        for destination, pages in ((overlap_dest(), ["alpha", "beta"]), (tagged_overlap_dest(), ["solo-a", "solo-b"])):
            texts += [records.canonical([destination["destination_id"], f"visit-{number}", pages]) for number in range(43)]
        source = self.TEMPLATE[self.TEMPLATE.index("var K256"):self.TEMPLATE.index("function sharedIndex")]
        self.assertEqual([hashlib.sha256(text.encode("utf-8")).hexdigest() for text in texts],
                         self.by_node(source + "function answer(text) { return sha256Hex(text); }", texts))

    def test_the_two_length_words_are_the_high_and_low_32_bits_of_the_bit_length(self):
        line = next(line for line in self.TEMPLATE.splitlines() if line.strip().startswith("var hi = "))
        lengths = [0, 8, 2 ** 32 - 8, 2 ** 32, 2 ** 32 + 8, 5 * 2 ** 32 + 800, 2 ** 50 + 16]
        self.assertEqual([[bits >> 32, bits % 2 ** 32] for bits in lengths],
                         self.by_node("function answer(bitLen) { " + line + " return [hi, lo]; }", lengths))


if __name__ == "__main__":
    unittest.main()
