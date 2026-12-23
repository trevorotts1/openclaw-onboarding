"""F19 — YouTube and TikTok creative: separate placement specs, asset requests, checks and acceptance."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.core.contracts import records, tables  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.adapters.plai.video import (  # noqa: E402
    CHANNELS, GOALS, PLATFORM_STATUSES, PROVIDER_MODE, asset_request, check_creative, objective_for,
    placement_spec, platform_acceptance,
)


def contract_example(name):
    return copy.deepcopy(tables.examples()["contracts"][name])


DESTINATION = contract_example("destination")
BINDING = contract_example("binding")


def link_for(channel, page_key="solo", tag="solo", **changes):
    address = {"solo": "https://www.example.com/solo", "main": "https://www.example.com/class"}[page_key]
    if tag is not None:
        address += f"?aud={tag}"
    return records.check_shape("link", {"page_key": page_key, "audience_tag": tag, "place": channel,
                                        "address": address, **changes})


def footage_for(channel, **changes):
    spec = placement_spec(channel)
    return {"file": "runs/run-a/ads/video.mp4", "sha256": "a" * 64, "width": spec["width"], "height": spec["height"],
            "source_aspect": spec["aspect_ratio"], "resized_square": False, "duration_seconds": 30,
            "container": "mp4", "video_codec": "h264", "frame_rate": 30, "file_bytes": 25 * 1024 * 1024,
            "approved": True, **changes}


def assets_for(channel, **changes):
    spec = placement_spec(channel)
    assets = {
        "footage": footage_for(channel),
        "script": {"text": "Open with the promise and show the class.", "approved": True},
        "captions": {"file": "runs/run-a/ads/captions.srt", "format": "srt", "approved": True},
        "safe_crop": {"aspect_ratio": spec["aspect_ratio"], "width": spec["width"], "height": spec["height"],
                      "text_safe": True, "ui_clear": True, "verified": True},
        "rights": {"usage_scope": "This client's own ads on this channel", "channels": [channel], "approved": True},
    }
    if spec["thumbnail"]["required"]:
        assets["thumbnail"] = {"file": "runs/run-a/ads/thumbnail.jpg", "sha256": "b" * 64, "width": 1280, "height": 720,
                               "format": "jpg", "approved": True}
    assets.update(changes)
    return assets


def credit_for(channel):
    treatment = placement_spec(channel)["view_through"]
    return {"click_metric": treatment["click_metric"], "view_through_metric": treatment["view_through_metric"],
            "separate_from_click": True, "counts_as_click": False, "counts_as_page_visit": False}


def package_for(channel="youtube", goal="click"):
    return {
        "channel": channel,
        "goal": goal,
        "objective": objective_for(channel, goal)["objective"],
        "assets": assets_for(channel),
        "link": link_for(channel) if goal == "click" else None,
        "native_form_id": "form-1" if goal == "native_lead" else None,
        "credit": credit_for(channel),
    }


class TestSeparatePlacementSpecs(unittest.TestCase):
    def test_youtube_and_tiktok_have_their_own_spec(self):
        youtube, tiktok = placement_spec("youtube"), placement_spec("tiktok")
        self.assertEqual(("16:9", 1920, 1080), (youtube["aspect_ratio"], youtube["width"], youtube["height"]))
        self.assertEqual(("9:16", 1080, 1920), (tiktok["aspect_ratio"], tiktok["width"], tiktok["height"]))
        self.assertEqual(("youtube", "tiktok"), (youtube["link_place"], tiktok["link_place"]))
        self.assertNotEqual((youtube["min_duration_seconds"], youtube["max_duration_seconds"]),
                            (tiktok["min_duration_seconds"], tiktok["max_duration_seconds"]))
        self.assertTrue(youtube["thumbnail"]["required"])
        self.assertFalse(tiktok["thumbnail"]["required"])
        self.assertFalse(youtube["safe_crop"]["ui_clear_required"])
        self.assertTrue(tiktok["safe_crop"]["ui_clear_required"])
        for bad in ("meta", "google_search", "", None, "YouTube"):
            with self.assertRaises(Refusal):
                placement_spec(bad)

    def test_a_spec_copy_cannot_change_the_next_call(self):
        first = placement_spec("youtube")
        first["aspect_ratio"] = "1:1"
        first["width"] = 1080
        again = placement_spec("youtube")
        self.assertEqual(("16:9", 1920), (again["aspect_ratio"], again["width"]))

    def test_click_and_native_lead_goals_map_separately_for_each_channel(self):
        seen = {}
        for channel in CHANNELS:
            for goal in GOALS:
                mapping = objective_for(channel, goal)
                self.assertEqual((channel, goal), (mapping["channel"], mapping["goal"]))
                seen[(channel, goal)] = (mapping["objective"], mapping["destination"])
        self.assertEqual(4, len(set(seen.values())))
        click, lead = objective_for("youtube", "click"), objective_for("youtube", "native_lead")
        self.assertEqual(("web_page", True, False),
                         (click["destination"], click["link_required"], click["native_form_required"]))
        self.assertEqual(("native_form", False, True),
                         (lead["destination"], lead["link_required"], lead["native_form_required"]))
        self.assertEqual("youtube_click_website", click["objective"])
        self.assertEqual("youtube_native_lead_form", lead["objective"])
        self.assertEqual("tiktok_click_website", objective_for("tiktok", "click")["objective"])
        self.assertEqual("tiktok_native_lead_form", objective_for("tiktok", "native_lead")["objective"])
        with self.assertRaises(Refusal):
            objective_for("youtube", "traffic")
        with self.assertRaises(Refusal):
            objective_for("meta", "click")

    def test_asset_request_asks_for_footage_script_thumbnail_where_applicable_captions_crop_and_rights(self):
        youtube = asset_request("youtube", "click")
        self.assertEqual(["footage", "script", "thumbnail", "captions", "safe_crop", "rights"],
                         [item["asset"] for item in youtube["items"]])
        self.assertTrue(all(item["required"] for item in youtube["items"]))
        self.assertEqual([], youtube["not_applicable"])
        self.assertEqual("youtube_click_website", youtube["objective"])
        tiktok = asset_request("tiktok", "native_lead")
        self.assertEqual(["footage", "script", "captions", "safe_crop", "rights"],
                         [item["asset"] for item in tiktok["items"]])
        self.assertEqual(["thumbnail"], tiktok["not_applicable"])
        self.assertEqual("tiktok_native_lead_form", tiktok["objective"])
        self.assertEqual("review_only_export", tiktok["provider_mode"])
        self.assertIn("not proven", tiktok["note"])
        by_name = {item["asset"]: item["requirements"] for item in youtube["items"]}
        self.assertEqual(("16:9", 1920, 1080),
                         (by_name["footage"]["aspect_ratio"], by_name["footage"]["width"], by_name["footage"]["height"]))
        self.assertEqual(("srt", "vtt"), tuple(by_name["captions"]["formats"]))
        self.assertEqual([1280, 720], [by_name["thumbnail"]["width"], by_name["thumbnail"]["height"]])
        self.assertTrue(by_name["footage"]["native_framing"])
        self.assertIn("resized square", by_name["footage"]["note"])
        with self.assertRaises(Refusal):
            asset_request("youtube", "traffic")


class TestResizedSquareIsInsufficient(unittest.TestCase):
    def test_valid_packages_pass_for_both_channels_and_both_goals(self):
        for channel in CHANNELS:
            for goal in GOALS:
                package = package_for(channel, goal)
                before = copy.deepcopy(package)
                report = check_creative(package, destination=DESTINATION, binding=BINDING)
                self.assertTrue(report["ok"], (channel, goal, report["problems"]))
                self.assertEqual([], report["problems"])
                self.assertEqual(before, package)
                self.assertEqual("review_only_export", report["provider_mode"])
                self.assertIn("nothing is submitted", report["provider_note"])

    def test_a_square_is_not_the_right_shape_on_either_channel(self):
        for channel in CHANNELS:
            package = package_for(channel)
            package["assets"]["footage"].update(width=1080, height=1080, source_aspect="1:1")
            report = check_creative(package)
            self.assertFalse(report["ok"])
            wanted = "needs 16:9" if channel == "youtube" else "needs 9:16"
            self.assertTrue(any(wanted in problem for problem in report["problems"]), report["problems"])

    def test_a_resized_square_flagged_as_such_is_refused_even_in_the_right_frame(self):
        for channel in CHANNELS:
            package = package_for(channel)
            package["assets"]["footage"]["resized_square"] = True
            report = check_creative(package)
            self.assertFalse(report["ok"])
            self.assertTrue(any("a resized square is insufficient" in problem for problem in report["problems"]),
                            report["problems"])
            package = package_for(channel)
            del package["assets"]["footage"]["resized_square"]
            self.assertTrue(any("a resized square is insufficient" in problem for problem in
                                check_creative(package)["problems"]))

    def test_a_square_source_stretched_or_cropped_to_the_frame_is_refused(self):
        for channel in CHANNELS:
            package = package_for(channel)
            package["assets"]["footage"]["source_aspect"] = "1:1"
            problems = check_creative(package)["problems"]
            self.assertTrue(any("captured in '1:1' is insufficient" in problem for problem in problems), problems)
            self.assertTrue(any("a resized square is insufficient" in problem for problem in problems), problems)

    def test_wrong_frame_shapes_and_too_small_frames_are_refused(self):
        package = package_for("youtube")
        package["assets"]["footage"].update(width=1080, height=1920, source_aspect="9:16")
        problems = check_creative(package)["problems"]
        self.assertTrue(any("needs 16:9 video" in problem for problem in problems), problems)

        package = package_for("tiktok")
        package["assets"]["footage"].update(width=1920, height=1080, source_aspect="16:9")
        problems = check_creative(package)["problems"]
        self.assertTrue(any("needs 9:16 video" in problem for problem in problems), problems)

        package = package_for("youtube")
        package["assets"]["footage"].update(width=1280, height=720)
        problems = check_creative(package)["problems"]
        self.assertTrue(any("needs at least 1920x1080" in problem for problem in problems), problems)

        package = package_for("tiktok")
        package["assets"]["footage"].update(width=720, height=1280)
        problems = check_creative(package)["problems"]
        self.assertTrue(any("needs at least 1080x1920" in problem for problem in problems), problems)


class TestMediaAndAssets(unittest.TestCase):
    def test_each_channel_checks_its_own_container_codec_frame_rate_and_file_size(self):
        for channel in CHANNELS:
            for field, value, word in (("container", "avi", "container must be one of"),
                                       ("video_codec", "vp9", "video codec must be one of"),
                                       ("frame_rate", 10, "frame rate must be between"),
                                       ("file_bytes", 900 * 1024 * 1024, "file_bytes must be a positive"),
                                       ("container", "mp4", None)):
                package = package_for(channel)
                package["assets"]["footage"][field] = value
                problems = check_creative(package)["problems"]
                if word is None:
                    self.assertEqual([], problems)
                else:
                    self.assertTrue(any(word in problem for problem in problems), (channel, field, problems))

    def test_a_missing_or_unapproved_footage_package_is_refused(self):
        package = package_for("youtube")
        del package["assets"]["footage"]
        problems = check_creative(package)["problems"]
        self.assertTrue(any(problem.startswith("media: approved footage is required") for problem in problems))

        package = package_for("youtube")
        package["assets"]["footage"]["approved"] = False
        self.assertTrue(any("the footage must be approved" in problem for problem in check_creative(package)["problems"]))

        package = package_for("youtube")
        package["assets"]["footage"]["sha256"] = "not-a-digest"
        self.assertTrue(any("footage: sha256" in problem for problem in check_creative(package)["problems"]))

        package = package_for("youtube")
        package["assets"]["footage"]["file"] = "/outside/video.mp4"
        self.assertTrue(any("footage: file" in problem for problem in check_creative(package)["problems"]))

        package = package_for("youtube")
        del package["assets"]
        problems = check_creative(package)["problems"]
        self.assertTrue(any(problem.startswith("assets:") for problem in problems))

        package = package_for("youtube")
        package["assets"]["video"] = {}
        problems = check_creative(package)["problems"]
        self.assertTrue(any("'video' is not one of" in problem for problem in problems), problems)

    def test_thumbnail_is_required_for_youtube_and_not_asked_for_tiktok(self):
        package = package_for("youtube")
        del package["assets"]["thumbnail"]
        self.assertTrue(any(problem.startswith("thumbnail:") for problem in check_creative(package)["problems"]))
        for field, value in (("width", 1080), ("height", 1080), ("format", "gif"), ("approved", False), ("sha256", "zz")):
            package = package_for("youtube")
            package["assets"]["thumbnail"][field] = value
            self.assertTrue(any("thumbnail:" in problem for problem in check_creative(package)["problems"]), field)
        tiktok = package_for("tiktok")
        self.assertNotIn("thumbnail", tiktok["assets"])
        self.assertTrue(check_creative(tiktok)["ok"])

    def test_script_and_captions_are_required_approved_and_well_formed(self):
        package = package_for("youtube")
        del package["assets"]["script"]
        self.assertTrue(any(problem.startswith("script:") for problem in check_creative(package)["problems"]))
        package = package_for("youtube")
        package["assets"]["script"]["approved"] = False
        self.assertTrue(any(problem.startswith("script:") for problem in check_creative(package)["problems"]))
        for channel in CHANNELS:
            for change, word in (({"format": "txt"}, "captions: format must be one of"),
                                 ({"approved": False}, "captions: the caption file must be approved"),
                                 ({"file": "/absolute/captions.srt"}, "captions: file"),
                                 ({}, "captions: approved captions are required")):
                package = package_for(channel)
                if change:
                    package["assets"]["captions"].update(change)
                else:
                    del package["assets"]["captions"]
                problems = check_creative(package)["problems"]
                self.assertTrue(any(word in problem for problem in problems), (channel, change, problems))

    def test_safe_crop_must_match_the_frame_and_keep_text_clear(self):
        for channel in CHANNELS:
            package = package_for(channel)
            package["assets"]["safe_crop"]["verified"] = False
            self.assertTrue(any("safe_crop: the safe crop must be verified" in problem
                                for problem in check_creative(package)["problems"]))
            package = package_for(channel)
            package["assets"]["safe_crop"]["aspect_ratio"] = "1:1"
            self.assertTrue(any("safe_crop: the crop must be set for" in problem
                                for problem in check_creative(package)["problems"]))
            package = package_for(channel)
            package["assets"]["safe_crop"].update(width=640, height=360)
            self.assertTrue(any("safe_crop: the crop must match the video's own frame" in problem
                                for problem in check_creative(package)["problems"]))
            package = package_for(channel)
            package["assets"]["safe_crop"]["text_safe"] = False
            self.assertTrue(any("safe_crop: text and call to action" in problem
                                for problem in check_creative(package)["problems"]))
        package = package_for("tiktok")
        package["assets"]["safe_crop"]["ui_clear"] = False
        self.assertTrue(any("safe_crop: keep text clear of the platform's interface zones" in problem
                            for problem in check_creative(package)["problems"]))
        package = package_for("youtube")
        package["assets"]["safe_crop"]["ui_clear"] = False
        self.assertTrue(check_creative(package)["ok"], "ui_clear is a TikTok-only safe-crop rule")

    def test_rights_must_be_approved_and_cover_the_channel(self):
        for channel in CHANNELS:
            other = "tiktok" if channel == "youtube" else "youtube"
            for change, word in (({"approved": False}, "rights: the usage rights must be approved"),
                                 ({"channels": [other]}, "rights: the approved rights must name"),
                                 ({"usage_scope": ""}, "rights: usage_scope"),
                                 ({"usage_scope": "a\nb"}, "rights: usage_scope")):
                package = package_for(channel)
                package["assets"]["rights"].update(change)
                problems = check_creative(package)["problems"]
                self.assertTrue(any(word in problem for problem in problems), (channel, change, problems))
        package = package_for("youtube")
        del package["assets"]["rights"]
        self.assertTrue(any("rights: approved rights" in problem for problem in check_creative(package)["problems"]))


class TestDurationAndObjective(unittest.TestCase):
    def test_duration_is_checked_against_each_channels_own_bounds(self):
        for channel, good, bad in (("youtube", (6, 30, 60), (5.9, 61)),
                                   ("tiktok", (9, 30, 60), (8.9, 61))):
            for seconds in good:
                package = package_for(channel)
                package["assets"]["footage"]["duration_seconds"] = seconds
                report = check_creative(package)
                self.assertTrue(report["ok"], (channel, seconds, report["problems"]))
            for seconds in bad:
                package = package_for(channel)
                package["assets"]["footage"]["duration_seconds"] = seconds
                problems = check_creative(package)["problems"]
                self.assertTrue(any(problem.startswith("duration:") for problem in problems), (channel, seconds, problems))
        package = package_for("tiktok")
        package["assets"]["footage"]["duration_seconds"] = 7
        self.assertTrue(any(problem.startswith("duration:") for problem in check_creative(package)["problems"]),
                        "seven seconds is fine for YouTube and too short for TikTok")
        package = package_for("youtube")
        package["assets"]["footage"]["duration_seconds"] = 7
        self.assertTrue(check_creative(package)["ok"])

    def test_duration_must_be_a_number(self):
        package = package_for("youtube")
        package["assets"]["footage"]["duration_seconds"] = "30"
        self.assertTrue(any(problem.startswith("duration:") for problem in check_creative(package)["problems"]))

    def test_each_channel_and_goal_has_exactly_its_own_objective(self):
        for channel in CHANNELS:
            other = "tiktok" if channel == "youtube" else "youtube"
            for goal in GOALS:
                package = package_for(channel, goal)
                package["objective"] = objective_for(other, goal)["objective"]
                problems = check_creative(package)["problems"]
                self.assertTrue(any(problem.startswith("objective:") for problem in problems), (channel, goal))
                package = package_for(channel, goal)
                package["objective"] = "traffic"
                problems = check_creative(package)["problems"]
                self.assertTrue(any(problem.startswith("objective:") for problem in problems), (channel, goal))
        package = package_for("youtube", "click")
        del package["objective"]
        self.assertTrue(any(problem.startswith("objective:") for problem in check_creative(package)["problems"]))
        package = package_for("youtube", "click")
        package["objective"] = objective_for("youtube", "native_lead")["objective"]
        self.assertTrue(any(problem.startswith("objective:") for problem in check_creative(package)["problems"]))


class TestLinkAndGoalValidation(unittest.TestCase):
    def test_a_click_link_must_be_that_channels_approved_link(self):
        package = package_for("youtube")
        package["link"] = link_for("meta")
        problems = check_creative(package)["problems"]
        self.assertTrue(any("place is 'youtube'" in problem for problem in problems), problems)

        package = package_for("tiktok")
        package["link"] = link_for("youtube")
        problems = check_creative(package)["problems"]
        self.assertTrue(any("place is 'tiktok'" in problem for problem in problems), problems)

        package = package_for("tiktok")
        package["link"] = None
        self.assertTrue(any("needs the approved destination link" in problem
                            for problem in check_creative(package)["problems"]))

        package = package_for("youtube")
        package["link"] = {"page_key": "solo", "audience_tag": "solo", "place": "youtube",
                           "address": "http://www.example.com/solo"}
        self.assertTrue(any(problem.startswith("link:") for problem in check_creative(package)["problems"]))

    def test_a_click_link_is_checked_against_the_destination_when_it_is_given(self):
        package = package_for("youtube")
        package["link"] = {"page_key": "creators", "audience_tag": "creators", "place": "youtube",
                           "address": "https://www.example.com/creators?aud=creators"}
        problems = check_creative(package, destination=DESTINATION)["problems"]
        self.assertTrue(any("not published" in problem for problem in problems), problems)

        package = package_for("youtube")
        package["link"]["address"] = "https://www.example.com/elsewhere?aud=solo"
        problems = check_creative(package, destination=DESTINATION)["problems"]
        self.assertTrue(any("not the page's own address" in problem for problem in problems), problems)

        package = package_for("youtube")
        package["link"] = link_for("youtube", page_key="solo", tag="creators")
        problems = check_creative(package, destination=DESTINATION)["problems"]
        self.assertTrue(any("audience tag does not match" in problem for problem in problems), problems)

        package = package_for("youtube")
        package["link"] = link_for("youtube", page_key="solo", tag="nobody")
        problems = check_creative(package, destination=DESTINATION)["problems"]
        self.assertTrue(any("not one the owner approved" in problem for problem in problems), problems)

        package = package_for("youtube")
        package["link"] = {"page_key": "missing", "audience_tag": None, "place": "youtube",
                           "address": "https://www.example.com/missing"}
        problems = check_creative(package, destination=DESTINATION)["problems"]
        self.assertTrue(any("has no page" in problem for problem in problems), problems)

        broken = copy.deepcopy(DESTINATION)
        del broken["approved_tags"]
        problems = check_creative(package_for("youtube"), destination=broken)["problems"]
        self.assertTrue(any(problem.startswith("destination:") for problem in problems), problems)

    def test_a_badly_formed_destination_record_is_refused_not_ignored(self):
        broken = copy.deepcopy(DESTINATION)
        del broken["run_id"]
        problems = check_creative(package_for("youtube"), destination=broken)["problems"]
        self.assertTrue(any(problem.startswith("destination:") for problem in problems), problems)

    def test_binding_checks_the_channel_and_the_bound_domain(self):
        binding = contract_example("binding")
        binding["channel"] = "tiktok"
        problems = check_creative(package_for("youtube"), binding=binding)["problems"]
        self.assertTrue(any("binding is for tiktok" in problem for problem in problems), problems)

        binding = contract_example("binding")
        binding["domain"] = "elsewhere.example.com"
        problems = check_creative(package_for("youtube"), binding=binding)["problems"]
        self.assertTrue(any("bound domain" in problem for problem in problems), problems)

        binding = contract_example("binding")
        binding["channel"] = "youtube"
        self.assertTrue(check_creative(package_for("youtube"), binding=binding)["ok"])

        broken = contract_example("binding")
        del broken["location_id"]
        problems = check_creative(package_for("youtube"), binding=broken)["problems"]
        self.assertTrue(any(problem.startswith("binding:") for problem in problems), problems)

    def test_native_lead_goals_need_a_bound_form_and_carry_no_landing_link(self):
        for channel in CHANNELS:
            valid = check_creative(package_for(channel, "native_lead"), destination=DESTINATION, binding=BINDING)
            self.assertTrue(valid["ok"], (channel, valid["problems"]))

            package = package_for(channel, "native_lead")
            package["native_form_id"] = None
            problems = check_creative(package)["problems"]
            self.assertTrue(any(problem.startswith("native_form_id:") for problem in problems), problems)

            package = package_for(channel, "native_lead")
            package["link"] = link_for(channel)
            self.assertTrue(any("carries no landing link" in problem
                                for problem in check_creative(package)["problems"]))

            package = package_for(channel, "click")
            package["native_form_id"] = "form-1"
            self.assertTrue(any("not a native form" in problem for problem in check_creative(package)["problems"]))


class TestViewThroughCredit(unittest.TestCase):
    def test_each_channel_states_its_own_view_through_treatment_and_the_report_carries_it(self):
        youtube = check_creative(package_for("youtube"))
        tiktok = check_creative(package_for("tiktok"))
        yt, tt = youtube["view_through"], tiktok["view_through"]
        self.assertEqual(("engaged_view", "youtube_engaged_view_conversions"), (yt["basis"], yt["view_through_metric"]))
        self.assertEqual(("video_view", "tiktok_view_through_conversions"), (tt["basis"], tt["view_through_metric"]))
        self.assertNotEqual(yt["view_through_metric"], tt["view_through_metric"])
        for treatment in (yt, tt):
            self.assertTrue(treatment["separate_from_click"])
            self.assertFalse(treatment["counts_as_click"])
            self.assertFalse(treatment["counts_as_page_visit"])
        self.assertNotEqual(yt["page_results_from"], tt["page_results_from"])

    def test_view_through_credit_is_never_folded_into_clicks_or_page_visits(self):
        for channel in CHANNELS:
            for change, word in (
                    ({"counts_as_click": True}, "never counted as a click or as a page visit"),
                    ({"counts_as_page_visit": True}, "never counted as a click or as a page visit"),
                    ({"separate_from_click": False}, "must stay separate from click results"),
                    ({"view_through_metric": "conversions"}, "view-through is reported as"),
                    ({"click_metric": "clicks"}, "clicks are reported as")):
                package = package_for(channel)
                package["credit"].update(change)
                problems = check_creative(package)["problems"]
                self.assertTrue(any(word in problem for problem in problems), (channel, change, problems))
            package = package_for(channel)
            del package["credit"]
            self.assertTrue(any(problem.startswith("credit:") for problem in check_creative(package)["problems"]))
            package = package_for(channel)
            package["credit"]["view_through_metric"] = credit_for(channel)["click_metric"]
            problems = check_creative(package)["problems"]
            self.assertTrue(any("separate metric names" in problem for problem in problems), problems)


class TestVerifiedPlatformAcceptance(unittest.TestCase):
    def read_back(self, channel="youtube", **changes):
        return {"channel": channel, "status": "live", "verified": True, "provider_ref": "campaign-1",
                "read_back_at": "2026-12-22T14:30:00Z", **changes}

    def test_only_a_verified_live_read_back_is_accepted(self):
        answer = platform_acceptance("youtube", self.read_back())
        self.assertEqual((True, "live", True, []),
                         (answer["accepted"], answer["platform_status"], answer["verified"], answer["problems"]))
        for channel in CHANNELS:
            self.assertTrue(platform_acceptance(channel, self.read_back(channel=channel))["accepted"])
        for status, word in (("under_review", "in review is not running"), ("submitted", "not live yet"),
                             ("rejected", "rejected"), ("unknown", "status as unknown")):
            answer = platform_acceptance("youtube", self.read_back(status=status))
            self.assertEqual((False, status, True),
                             (answer["accepted"], answer["platform_status"], answer["verified"]), status)
            self.assertIn(word, answer["line"])

    def test_a_local_flag_or_missing_evidence_is_not_acceptance(self):
        for change in ({"verified": False}, {"verified": "yes"}, {"verified": None}):
            answer = platform_acceptance("youtube", self.read_back(**change))
            self.assertEqual((False, "unknown", False),
                             (answer["accepted"], answer["platform_status"], answer["verified"]))
            self.assertTrue(any("verified ad platform read-back" in problem for problem in answer["problems"]))
            self.assertTrue(answer["line"].startswith("No verified ad platform read-back"))
        for change, word in (({"provider_ref": None}, "provider's reference"),
                             ({"provider_ref": "not an id"}, "provider's reference"),
                             ({"read_back_at": "yesterday"}, "when it was read"),
                             ({"read_back_at": None}, "when it was read"),
                             ({"status": "running"}, "status must be one of")):
            answer = platform_acceptance("youtube", self.read_back(**change))
            self.assertFalse(answer["accepted"], change)
            self.assertEqual("unknown", answer["platform_status"])
            self.assertTrue(any(word in problem for problem in answer["problems"]), (change, answer["problems"]))
        for read_back in (None, "live", 3, []):
            answer = platform_acceptance("tiktok", read_back)
            self.assertEqual((False, "unknown", False),
                             (answer["accepted"], answer["platform_status"], answer["verified"]))
            self.assertTrue(answer["problems"])

    def test_a_read_back_for_another_channel_or_an_unknown_channel_is_refused(self):
        answer = platform_acceptance("youtube", self.read_back(channel="tiktok"))
        self.assertFalse(answer["accepted"])
        self.assertTrue(any("not youtube" in problem for problem in answer["problems"]), answer["problems"])
        with self.assertRaises(Refusal):
            platform_acceptance("meta", self.read_back(channel="meta"))

    def test_a_package_with_a_read_back_is_only_ok_when_it_is_verified_live(self):
        package = package_for("youtube")
        package["read_back"] = self.read_back()
        report = check_creative(package)
        self.assertTrue(report["ok"], report["problems"])
        self.assertTrue(report["acceptance"]["accepted"])

        package = package_for("youtube")
        package["read_back"] = self.read_back(status="under_review")
        report = check_creative(package)
        self.assertFalse(report["ok"])
        self.assertTrue(any(problem.startswith("acceptance:") and "in review is not running" in problem
                            for problem in report["problems"]), report["problems"])

        package = package_for("youtube")
        package["read_back"] = self.read_back(verified=False)
        report = check_creative(package)
        self.assertFalse(report["ok"])
        self.assertFalse(report["acceptance"]["accepted"])
        self.assertTrue(any(problem.startswith("acceptance:") for problem in report["problems"]), report["problems"])

    def test_the_statuses_are_the_frozen_ads_launch_statuses(self):
        self.assertEqual(("submitted", "under_review", "live", "rejected", "unknown"), PLATFORM_STATUSES)
        self.assertEqual("live", next(status for status in PLATFORM_STATUSES if status == "live"))
        self.assertEqual("review_only_export", PROVIDER_MODE)


class TestPackageShapeAndRefusals(unittest.TestCase):
    def test_a_package_that_is_not_an_object_or_names_an_unknown_channel_or_goal_is_refused(self):
        for bad in (None, "youtube", [], 3):
            with self.assertRaises(Refusal):
                check_creative(bad)
        with self.assertRaises(Refusal):
            check_creative({"channel": "meta", "goal": "click"})
        with self.assertRaises(Refusal):
            check_creative({"channel": "youtube", "goal": "traffic"})

    def test_every_problem_is_reported_at_once(self):
        package = package_for("youtube")
        package["objective"] = "traffic"
        package["assets"]["footage"]["container"] = "avi"
        package["assets"]["footage"]["duration_seconds"] = 61
        del package["credit"]
        report = check_creative(package)
        self.assertFalse(report["ok"])
        for prefix in ("objective:", "media:", "duration:", "credit:"):
            self.assertTrue(any(problem.startswith(prefix) for problem in report["problems"]), (prefix, report["problems"]))

    def test_the_report_carries_the_spec_and_the_request_that_were_checked(self):
        report = check_creative(package_for("tiktok", "native_lead"))
        self.assertEqual("tiktok", report["spec"]["channel"])
        self.assertEqual("tiktok_native_lead_form", report["objective"])
        self.assertEqual(["thumbnail"], report["request"]["not_applicable"])
        self.assertEqual("review_only_export", report["provider_mode"])


if __name__ == "__main__":
    unittest.main()
