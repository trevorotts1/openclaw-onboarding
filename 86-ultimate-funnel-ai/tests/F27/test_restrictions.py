"""F27-A1: inspect W01 and W02 entry restrictions by page, by form and by channel."""
import unittest

from ufa.core.contracts import records
from ufa.journeys.forms import marks, restrictions

NATIVE = (
    {"location_id": "location-a", "channel": "meta_lead", "page_key": "solo", "version": "A",
     "form_id": "meta-form-a", "page_id": "meta-page-1"},
    {"location_id": "location-a", "channel": "meta_lead", "page_key": "solo", "version": "B",
     "form_id": "meta-form-b", "page_id": "meta-page-1"},
    {"location_id": "location-a", "channel": "tiktok_lead", "page_key": "solo", "version": "A",
     "form_id": "tiktok-form-a"},
    {"location_id": "location-a", "channel": "tiktok_lead", "page_key": "solo", "version": "B",
     "form_id": "tiktok-form-b"},
)


def form_copy(version="A", form_id=None, location_id="location-a", page_key="solo"):
    form_id = form_id or f"form-{page_key}-{version.lower()}"
    return records.new(
        "stored_record", client_id="client-a", workspace_id="workspace-a", location_id=location_id, run_id="run-a",
        kind=restrictions.FORM_COPY, record_id=f"run-a:{page_key}:{version}", revision=1,
        body={"form_id": form_id, "page_key": page_key, "version": version,
              "version_tag": marks.version_tag(page_key, version)})


def good_rows():
    return restrictions.entries([form_copy("A"), form_copy("B")], NATIVE)


class TestRestrictions(unittest.TestCase):
    def test_every_entry_names_its_page_its_form_and_its_channel(self):
        result = restrictions.inspect(good_rows())
        self.assertTrue(result["ok"], result["problems"])
        self.assertEqual([], result["problems"])
        self.assertEqual(6, len(result["rows"]))
        for row in result["rows"]:
            self.assertTrue(row["restricted"])
            self.assertEqual([], row["problems"])
            self.assertEqual({"by_page": row["page_key"], "by_form": row["form_id"], "by_channel": row["channel"]},
                             row["restrictions"])
        web = [row for row in result["rows"] if row["workflow"] == "W01"]
        self.assertEqual({("A", "form-solo-a"), ("B", "form-solo-b")},
                         {(row["version"], row["form_id"]) for row in web})
        self.assertEqual({"ufa-solo-a", "ufa-solo-b"}, {row["version_tag"] for row in web})
        meta = [row for row in result["rows"] if row["channel"] == "meta_lead"]
        self.assertTrue(all(row["page_id"] == "meta-page-1" for row in meta))
        self.assertTrue(all("page_id" not in row for row in result["rows"] if row["channel"] == "tiktok_lead"))

    def test_inspection_refuses_an_entry_that_is_not_restricted_by_page_form_or_channel(self):
        base = good_rows()[0]
        cases = [
            ({"form_id": ""}, "not restricted to one selected form"),
            ({"form_id": None}, "not restricted to one selected form"),
            ({"page_key": ""}, "not restricted to one page"),
            ({"page_key": None}, "not restricted to one page"),
            ({"channel": "email"}, "is not a form channel"),
            ({"channel": "meta_lead"}, "W01 does not start on meta_lead"),
            ({"version": "C"}, "not restricted to one version"),
            ({"version_tag": "ufa-solo-b"}, "does not belong to solo A"),
            ({"location_id": ""}, "no location is named"),
            ({"form_id": "lane/../other"}, "not restricted to one selected form"),
        ]
        for change, wanted in cases:
            with self.subTest(change=change):
                result = restrictions.inspect([{**base, **change}])
                self.assertFalse(result["ok"])
                self.assertTrue(any(wanted in problem for problem in result["problems"]), result["problems"])
                self.assertFalse(result["rows"][0]["restricted"])
        native_web = {**good_rows()[2], "channel": "web_form"}
        result = restrictions.inspect([native_web])
        self.assertTrue(any("W02 does not start on web_form" in problem for problem in result["problems"]))

    def test_a_meta_lead_needs_page_is_and_form_is_and_a_tiktok_lead_only_its_form(self):
        base = good_rows()[2]
        no_page = {key: value for key, value in base.items() if key != "page_id"}
        result = restrictions.inspect([no_page])
        self.assertTrue(any("Page Is and its Form Is" in problem for problem in result["problems"]))
        tiktok_with_page = {**good_rows()[4], "page_id": "meta-page-1"}
        result = restrictions.inspect([tiktok_with_page])
        self.assertTrue(any("TikTok lead form is restricted to its form" in problem for problem in result["problems"]))

    def test_the_two_versions_and_the_two_channels_never_share_one_form(self):
        rows = good_rows()
        same_form = [dict(rows[0]), {**rows[1], "form_id": rows[0]["form_id"]}]
        result = restrictions.inspect(same_form)
        self.assertFalse(result["ok"])
        self.assertTrue(any("both versions of a page place their own copy" in problem for problem in result["problems"]))
        shared_with_native = [{**good_rows()[0], "form_id": "meta-form-a"}, good_rows()[2]]
        result = restrictions.inspect(shared_with_native)
        self.assertTrue(any("native lead form cannot also be the web form" in problem for problem in result["problems"]))
        two_forms_one_key = [rows[0], {**rows[0], "form_id": "form-other"}]
        result = restrictions.inspect(two_forms_one_key)
        self.assertTrue(any("two forms claim one page, version and channel" in problem for problem in result["problems"]))

    def test_entries_refuse_a_native_form_on_another_channel(self):
        with self.assertRaises(ValueError):
            restrictions.entries([], [{"location_id": "location-a", "channel": "web_form", "page_key": "solo",
                                       "version": "A", "form_id": "form-x"}])

    def test_match_is_by_location_form_and_channel(self):
        rows = good_rows()
        web = {"location_id": "location-a", "channel": "web_form", "form_id": "form-solo-a"}
        self.assertEqual(("W01", "solo", "A", "ufa-solo-a"),
                         tuple(restrictions.match(rows, web)[key] for key in ("workflow", "page_key", "version", "version_tag")))
        meta = {"location_id": "location-a", "channel": "meta_lead", "form_id": "meta-form-b", "page_id": "meta-page-1"}
        self.assertEqual(("W02", "B"), (restrictions.match(rows, meta)["workflow"], restrictions.match(rows, meta)["version"]))
        self.assertIsNone(restrictions.match(rows, {**meta, "page_id": "another-page"}))
        tiktok = {"location_id": "location-a", "channel": "tiktok_lead", "form_id": "tiktok-form-a"}
        self.assertEqual("W02", restrictions.match(rows, tiktok)["workflow"])
        self.assertIsNone(restrictions.match(rows, {**web, "location_id": "location-b"}))
        self.assertIsNone(restrictions.match(rows, {**web, "form_id": "form-other"}))
        self.assertIsNone(restrictions.match(rows, {**web, "channel": "meta_lead"}))


if __name__ == "__main__":
    unittest.main()
