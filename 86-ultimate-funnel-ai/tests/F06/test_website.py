"""F06-A4: the plain-website scan. Saved pages only; robots respected; a short time limit; nothing guessed."""
import json
import unittest

from support import (ABOUT, BLOG, CLASS, HOME, NOBRAND, PRICING, REFERENCE, MovingClock, SavedSites, fixture)
from ufa.campaign.intake import rules, website

PAGE = "https://www.example.com/class"
ROBOTS = PAGE.rsplit("/", 1)[0] + "/robots.txt"


class TestRobots(unittest.TestCase):
    def test_a_disallowed_path_is_refused_and_any_other_allowed(self):
        text = "User-agent: *\nDisallow: /private\nAllow: /private/open\n"
        self.assertFalse(website.robots_allows(text, "/private/report"))
        self.assertTrue(website.robots_allows(text, "/private/open/welcome"))
        self.assertTrue(website.robots_allows(text, "/class"))

    def test_a_site_that_disallows_everything_allows_nothing(self):
        self.assertFalse(website.robots_allows("User-agent: *\nDisallow: /\n", "/class"))

    def test_the_longest_rule_wins_and_a_tie_allows(self):
        text = "User-agent: *\nDisallow: /x\nAllow: /x/y\nDisallow: /tie\nAllow: /tie\n"
        self.assertTrue(website.robots_allows(text, "/x/y/page"))
        self.assertFalse(website.robots_allows(text, "/x/z"))
        self.assertTrue(website.robots_allows(text, "/tie/page"))

    def test_our_own_group_is_used_when_the_file_names_one(self):
        text = f"User-agent: {website.AGENT}\nDisallow: /secret\n\nUser-agent: *\nDisallow: /\n"
        self.assertFalse(website.robots_allows(text, "/secret/page"))
        self.assertTrue(website.robots_allows(text, "/class"))

    def test_no_rule_or_an_empty_disallow_allows_everything(self):
        for text in ("", "User-agent: *\nDisallow:\n", "# only a comment\n", "nothing here"):
            self.assertTrue(website.robots_allows(text, "/class"), text)
        self.assertTrue(website.robots_allows("User-agent: *\nDisallow: /a # trailing comment\n", "/b"))


class TestReadPage(unittest.TestCase):
    def facts(self, html, own_site=True, url=PAGE):
        facts, order = website.read_page(url, html, own_site=own_site)
        for fact in facts:
            rules.check_fact(fact)
        return facts, order

    def test_the_home_page_is_read_into_unconfirmed_facts_with_its_address(self):
        facts, order = self.facts(fixture("home.html"), url=HOME)
        by_name = {}
        for fact in facts:
            by_name.setdefault(fact["name"], []).append(fact)
        self.assertEqual("https://www.example.com/assets/logo.svg", by_name["logo"][0]["value"])
        self.assertEqual(["#112233", "#445566"], [f["value"] for f in by_name["brand_colour"]])
        self.assertIn(by_name["tone_of_writing"][0]["value"],
                      ("conversational", "formal", "enthusiastic", "direct", "plain"))
        self.assertEqual(["Evening class"], [f["value"] for f in by_name["product_or_offer"]])
        for fact in facts:
            self.assertEqual(HOME, fact["source"], fact)
            self.assertEqual("unconfirmed", fact["state"], fact)
        self.assertIn("offer", order)
        self.assertIn("form", order)
        self.assertIn("hero", order)

    def test_only_declared_brand_colours_are_taken_never_body_colours(self):
        facts, _ = self.facts(fixture("home.html"), url=HOME)
        values = [f["value"] for f in facts if f["name"] == "brand_colour"]
        self.assertNotIn("#222222", values)
        self.assertNotIn("#ffffff", values)

    def test_a_page_that_states_no_logo_or_colour_says_not_found_and_never_guesses(self):
        facts, _ = self.facts(fixture("nobrand.html"), url=NOBRAND)
        by_name = {f["name"]: f for f in facts}
        for name in ("logo", "brand_colour", "product_or_offer"):
            self.assertEqual("not found", by_name[name]["value"], name)
            self.assertEqual("not_found", by_name[name]["state"], name)
            self.assertEqual(NOBRAND, by_name[name]["source"], name)
        self.assertNotIn("#", json.dumps([f for f in facts if f["name"] == "brand_colour"]))

    def test_a_reference_page_gives_only_the_order_and_kind_of_its_sections(self):
        facts, order = self.facts(fixture("reference.html"), own_site=False, url=REFERENCE)
        self.assertEqual([], facts)
        self.assertEqual(["hero", "benefits", "story", "offer", "proof", "faq", "form", "footer"], order)
        text = json.dumps({"facts": facts, "section_order": order}).lower()
        for other_company in ("their", "aa0000", "other.example.net", "logo.png", "guaranteed", "$997"):
            self.assertNotIn(other_company, text)

    def test_the_tone_is_read_from_the_writing_and_always_unconfirmed(self):
        for label, html in (("conversational", "<p>You'll love this. You're going to get your outline. It's simple!</p>"),
                            ("formal", "<p>Participants are required to provide documentation in advance of the scheduled session. "
                                       "Registration shall be confirmed by the administrative office prior to attendance.</p>"),
                            ("plain", "<p>Registration opens Monday.</p>")):
            facts, _ = website.read_page(PAGE, f"<html><body>{html}</body></html>", own_site=True)
            tone = [f for f in facts if f["name"] == "tone_of_writing"][0]
            self.assertEqual(label, tone["value"])
            self.assertEqual("unconfirmed", tone["state"])


class TestScanPage(unittest.TestCase):
    def test_a_page_is_read_with_the_robots_file_first(self):
        sites = SavedSites()
        result = website.scan_page(CLASS, True, sites)
        self.assertIsNone(result["refused"])
        self.assertEqual([ROBOTS, CLASS], sites.calls)
        self.assertEqual([CLASS], result["visited"])
        self.assertTrue(result["facts"])
        self.assertIn("offer", result["section_order"])

    def test_a_disallowed_page_is_refused_and_never_fetched(self):
        sites = SavedSites(robots={"www.example.com": "User-agent: *\nDisallow: /class\n"})
        result = website.scan_page(CLASS, True, sites)
        self.assertEqual([], result["facts"])
        self.assertEqual([], result["section_order"])
        self.assertIn("robots file does not allow", result["refused"])
        self.assertEqual([ROBOTS], sites.calls)

    def test_a_robots_file_that_forbids_reading_is_refused(self):
        sites = SavedSites(robots={"*": website.Answer(403, "text/html", "")})
        result = website.scan_page(CLASS, True, sites)
        self.assertIn("robots file does not allow", result["refused"])
        self.assertEqual([ROBOTS], sites.calls)

    def test_a_robots_file_that_cannot_be_read_is_refused(self):
        sites = SavedSites(robots={"*": website.Answer(503, "text/plain", "")})
        result = website.scan_page(CLASS, True, sites)
        self.assertIn("robots file could not be read", result["refused"])
        self.assertEqual([ROBOTS], sites.calls)

    def test_a_missing_robots_file_allows_the_page(self):
        for status in (404, 410):
            sites = SavedSites(robots={"*": website.Answer(status, "text/plain", "")})
            self.assertIsNone(website.scan_page(CLASS, True, sites)["refused"])

    def test_a_page_that_answers_404_or_another_type_is_reported_not_filled_in(self):
        result = website.scan_page("https://www.example.com/nowhere", True, SavedSites())
        self.assertIn("answered 404", result["refused"])
        self.assertEqual([], result["facts"])
        pdf = website.scan_page(CLASS, True, SavedSites({CLASS: website.Answer(200, "application/pdf", "%PDF-1.4")}))
        self.assertIn("not an HTML page", pdf["refused"])

    def test_a_page_that_cannot_be_reached_is_reported(self):
        sites = SavedSites({CLASS: website.FetchFailed("connection refused")})
        result = website.scan_page(CLASS, True, sites)
        self.assertIn("could not be reached", result["refused"])
        self.assertEqual([], result["facts"])

    def test_the_short_time_limit_stops_the_scan(self):
        clock = MovingClock()
        class Slow:
            def __call__(self, url, timeout=None):
                clock.forward(11)
                return website.Answer(404, "text/plain", "")
        result = website.scan_page(CLASS, True, Slow(), now=clock, time_limit=10)
        self.assertIn("within the time limit", result["refused"])
        self.assertEqual([], result["facts"])

    def test_only_an_https_address_is_read(self):
        sites = SavedSites()
        result = website.scan_page("http://www.example.com/class", True, sites)
        self.assertIn("https", result["refused"])
        self.assertEqual([], sites.calls)

    def test_a_reference_page_keeps_no_fact_of_another_company(self):
        result = website.scan_page(REFERENCE, False, SavedSites())
        self.assertIsNone(result["refused"])
        self.assertEqual([], result["facts"])
        self.assertEqual(["hero", "benefits", "story", "offer", "proof", "faq", "form", "footer"], result["section_order"])


class TestScanSite(unittest.TestCase):
    def test_home_and_a_small_fixed_number_of_same_site_pages_are_read(self):
        sites = SavedSites()
        result = website.scan_site(HOME, sites)
        linked = [c for c in sites.calls if c not in (ROBOTS,) and not c.endswith("/robots.txt")]
        self.assertEqual(HOME, linked[0])
        same_site_pages = [c for c in linked[1:]]
        self.assertEqual(website.MAX_PAGES - 1, len(same_site_pages))
        self.assertEqual([CLASS, ABOUT, PRICING], same_site_pages)
        self.assertNotIn(BLOG, sites.calls, "only the small fixed number is read")
        self.assertNotIn("https://elsewhere.example.com/page", sites.calls, "another site is never fetched")
        self.assertEqual([HOME, CLASS, ABOUT, PRICING], [p["address"] for p in result["pages"]])
        self.assertTrue(all(p["read"] for p in result["pages"]))
        self.assertIsNone(result["refused"])

    def test_the_facts_found_once_stay_and_a_page_without_them_does_not_erase_them(self):
        result = website.scan_site(HOME, SavedSites())
        by_name = {}
        for fact in result["facts"]:
            by_name.setdefault(fact["name"], []).append(fact)
        self.assertEqual("https://www.example.com/assets/logo.svg", by_name["logo"][0]["value"])
        self.assertEqual(["#112233", "#445566"], [f["value"] for f in by_name["brand_colour"]])
        self.assertEqual(["Evening class"], [f["value"] for f in by_name["product_or_offer"]])
        self.assertTrue(all(f["state"] == "unconfirmed" for f in result["facts"]))

    def test_a_linked_page_that_fails_is_reported_and_the_rest_kept(self):
        sites = SavedSites({ABOUT: website.FetchFailed("timed out")})
        result = website.scan_site(HOME, sites)
        pages = {p["address"]: p for p in result["pages"]}
        self.assertTrue(pages[HOME]["read"])
        self.assertTrue(pages[CLASS]["read"])
        self.assertFalse(pages[ABOUT]["read"])
        self.assertIn("could not be reached", pages[ABOUT]["why"])
        self.assertTrue(pages[PRICING]["read"])
        self.assertIn("could not be reached", result["refused"])
        self.assertTrue(result["facts"], "the pages already read are kept")

    def test_a_home_page_that_is_refused_reports_it_and_reads_nothing_else(self):
        sites = SavedSites(robots={"www.example.com": "User-agent: *\nDisallow: /\n"})
        result = website.scan_site(HOME, sites)
        self.assertIn("robots file does not allow", result["refused"])
        self.assertEqual([], result["facts"])
        self.assertEqual([HOME], [p["address"] for p in result["pages"]])
        self.assertEqual([ROBOTS], sites.calls)

    def test_a_smaller_page_count_reads_no_more_than_asked(self):
        sites = SavedSites()
        result = website.scan_site(HOME, sites, max_pages=2)
        self.assertEqual([HOME, CLASS], [p["address"] for p in result["pages"]])
        self.assertNotIn(ABOUT, sites.calls)

    def test_the_time_limit_reports_the_pages_it_did_not_read(self):
        clock = MovingClock()

        class Slow:
            def __call__(self, url, timeout=None):
                if not url.endswith("/robots.txt"):
                    clock.forward(6)
                return SavedSites()(url)

        result = website.scan_site(HOME, Slow(), now=clock, time_limit=10)
        read = [p for p in result["pages"] if p["read"]]
        self.assertLess(len(read), website.MAX_PAGES)
        self.assertTrue(result["refused"])


if __name__ == "__main__":
    unittest.main()
