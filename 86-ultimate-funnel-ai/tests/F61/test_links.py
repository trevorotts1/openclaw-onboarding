"""F61-A8: the platform label table, the labels each tagged link carries, and what is left off."""
import copy
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H  # noqa: E402
from ufa.campaign.personas import rules  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402

ROW_KEYS = ("platform", "rule_section", "label", "value", "source", "confirmed_on", "confirmed")


def confirmed_rows():
    """The shipped label table with one row confirmed as a fictional fixture label (never shipped)."""
    rows = copy.deepcopy(rules.load_label_rows())
    rows[0].update(label="fx_campaign", value="{{campaign}}", confirmed_on="2026-12-22", confirmed=True)
    return rows


def by_place(plan):
    found = {}
    for link in plan["tagged_links"]:
        found.setdefault(link["place"], []).append(link)
    return found


class TestShippedLabelTable(unittest.TestCase):
    def test_the_table_starts_unconfirmed_with_no_label_written_from_memory(self):
        rows = rules.load_label_rows()
        self.assertEqual([], rules.label_table_problems(rows))
        self.assertEqual(13, len(rows))
        for row in rows:
            self.assertEqual(set(ROW_KEYS), set(row))
            self.assertFalse(row["confirmed"])
            self.assertIsNone(row["label"])
            self.assertIsNone(row["value"])
            self.assertIsNone(row["confirmed_on"])
            self.assertTrue(row["source"].startswith("https://"))

    def test_every_platform_and_rule_section_has_a_row_with_its_source(self):
        rows = rules.load_label_rows()
        self.assertEqual(list(rules.EXPECTED_LABEL_ROWS), [(r["platform"], r["rule_section"]) for r in rows])
        by_pair = {(r["platform"], r["rule_section"]): r for r in rows}
        self.assertIn("facebook.com", by_pair[("meta", "campaign")]["source"])
        self.assertIn("developers.facebook.com/docs/instagram/ads-api", by_pair[("meta", "ad")]["source"])
        self.assertIn("google.com", by_pair[("google_search", "keyword")]["source"])
        self.assertIn("google.com", by_pair[("youtube", "ad")]["source"])
        self.assertIn("tiktok.com", by_pair[("tiktok", "ad_group")]["source"])

    def test_an_unconfirmed_label_is_left_off_every_link_and_its_rule_section_is_not_working(self):
        world = H.World()
        world.propose_and_confirm()
        plan = world.build()["body"]
        labels = plan["platform_labels"]
        self.assertEqual(13, len(labels["left_off"]))
        self.assertEqual(13, len(labels["not_working"]))
        self.assertEqual(list(rules.EXPECTED_LABEL_ROWS),
                         [(r["platform"], r["rule_section"]) for r in labels["not_working"]])
        for row in labels["not_working"]:
            self.assertIn("not used", row["reason"])
        for link in plan["tagged_links"]:
            self.assertEqual([], link["labels"])
            self.assertEqual({"aud", "visit_ref"}, set(parse_qs(urlsplit(link["address"]).query)))
            if link["place"] in rules.AD_PLATFORMS:
                self.assertEqual(len(rules.label_rows_for(rules.load_label_rows(), link["place"])),
                                 len(link["labels_left_off"]))
                for row in link["labels_left_off"]:
                    self.assertIsNone(row["confirmed_on"])
                    self.assertTrue(row["source"].startswith("https://"))
                    self.assertIn("unconfirmed", row["why"])
            else:
                self.assertEqual([], link["labels_left_off"])


class TestAConfirmedLabel(unittest.TestCase):
    def test_a_confirmed_label_is_carried_with_its_source_and_date_and_its_section_works(self):
        world = H.World(labels=confirmed_rows())
        world.propose_and_confirm()
        plan = world.build()["body"]
        labels = plan["platform_labels"]
        self.assertEqual(12, len(labels["left_off"]))
        self.assertEqual(12, len(labels["not_working"]))
        self.assertNotIn(("meta", "campaign"),
                         [(r["platform"], r["rule_section"]) for r in labels["not_working"]])
        placed = by_place(plan)
        for place in ("email", "text"):
            for link in placed[place]:
                self.assertEqual([], link["labels"])
                self.assertEqual([], link["labels_left_off"])
                self.assertEqual({"aud", "visit_ref"}, set(parse_qs(urlsplit(link["address"]).query)))
        for place in rules.AD_PLATFORMS:
            for link in placed[place]:
                if place != "meta":
                    self.assertEqual([], link["labels"])
                    self.assertEqual(len(rules.label_rows_for(rules.load_label_rows(), place)),
                                     len(link["labels_left_off"]))
                    self.assertEqual({"aud", "visit_ref"}, set(parse_qs(urlsplit(link["address"]).query)))
                    continue
                self.assertEqual(1, len(link["labels"]))
                entry = link["labels"][0]
                self.assertEqual({"rule_section", "label", "value", "source", "confirmed_on"}, set(entry))
                self.assertEqual(("campaign", "fx_campaign", "{{campaign}}", "2026-12-22", H.LABEL_SOURCES["meta"]),
                                 (entry["rule_section"], entry["label"], entry["value"], entry["confirmed_on"],
                                  entry["source"]))
                self.assertEqual(["ad_group", "ad"], [r["rule_section"] for r in link["labels_left_off"]])
                query = parse_qs(urlsplit(link["address"]).query)
                self.assertEqual({"aud", "visit_ref", "fx_campaign"}, set(query))
                self.assertEqual(["{{campaign}}"], query["fx_campaign"])
                records_link = next(l for l in plan["links"]
                                    if l["page_key"] == link["page_key"] and l["place"] == "meta")
                self.assertEqual(link["address"], records_link["address"])


class TestBadLabelTables(unittest.TestCase):
    def test_a_confirmed_row_needs_its_label_value_date_and_a_plain_label(self):
        base = {"confirmed": True, "label": "fx_campaign", "value": "{{campaign}}", "confirmed_on": "2026-12-22"}
        for change in ({"label": None}, {"value": None}, {"confirmed_on": None}, {"confirmed_on": "22 Dec 2026"},
                       {"label": "bad label!"}, {"source": "not-a-url"}):
            with self.subTest(change=change):
                rows = copy.deepcopy(rules.load_label_rows())
                rows[0].update(base)
                rows[0].update(change)
                self.assertTrue(rules.label_table_problems(rows), change)
                with self.assertRaises(Refusal):
                    H.World(labels=rows)

    def test_an_unconfirmed_row_cannot_smuggle_a_label_name_written_from_memory(self):
        for change in ({"label": "utm_campaign"}, {"value": "{{campaign}}"}, {"confirmed_on": "2026-12-22"}):
            with self.subTest(change=change):
                rows = copy.deepcopy(rules.load_label_rows())
                rows[0].update(change)
                problems = rules.label_table_problems(rows)
                self.assertTrue(any("left off the link" in p for p in problems), change)
                with self.assertRaises(Refusal):
                    H.World(labels=rows)

    def test_a_missing_duplicate_unknown_or_bad_section_row_is_refused(self):
        missing = copy.deepcopy(rules.load_label_rows())[:-1]
        self.assertTrue(any("no row for" in p for p in rules.label_table_problems(missing)))
        duplicated = copy.deepcopy(rules.load_label_rows())
        duplicated.append(dict(duplicated[0]))
        self.assertTrue(any("listed twice" in p for p in rules.label_table_problems(duplicated)))
        unknown = copy.deepcopy(rules.load_label_rows())
        unknown[0]["platform"] = "bing"
        self.assertTrue(any("bing" in p for p in rules.label_table_problems(unknown)))
        bad_section = copy.deepcopy(rules.load_label_rows())
        bad_section[0]["rule_section"] = "device"
        self.assertTrue(any("device" in p for p in rules.label_table_problems(bad_section)))
        extra = copy.deepcopy(rules.load_label_rows())
        extra[0]["note"] = "x"
        self.assertTrue(any("unknown fields" in p for p in rules.label_table_problems(extra)))
        for broken in (missing, duplicated, unknown, bad_section, extra):
            with self.assertRaises(Refusal):
                H.World(labels=broken)


if __name__ == "__main__":
    unittest.main()
