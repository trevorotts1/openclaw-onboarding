"""Gemini Omni video is no longer used (owner order 2026-12-29): every video id of it runs as happywan/video,
480P by default, 720P at most, only at a listed price, or is refused before any spend.
Offline: fake transport and fake KIE answers, no key, no paid call."""
import copy
import json
import os
import tempfile
import unittest

from fakes import K, make
from test_request_checks_k4 import cat, create_schema

HAPPY = "happywan/video"
OLD = ("gemini-omni-video", "google/gemini-omni-video", "google/gemini-omni-flash-1-1", "gemini-omni-flash-1-1",
       "google/gemini-omni-flash-1-2", "gemini-omni-flash-1-2", "google/gemini-omni-flash-1-2-extend",
       "gemini-omni-flash-1-2-extend", "Gemini Omni")
URL = "https://example.com/a.png"
PRICE = ("HappyWan Video is billed per second of generated video: 10 credits ($0.05)/s at 480P, "
         "20 credits ($0.10)/s at 720P, 40 credits ($0.20)/s at 1080P.")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"video-bytes"
REGISTRY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references", "kie-model-registry.json")


def happy_row():
    with open(REGISTRY, encoding="utf-8") as f:
        return next(m for m in json.load(f)["models"] if m["id"] == HAPPY)


class OmniIsHappyWan(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name

    def adapter(self, price=PRICE, mode="active"):
        return make(tempfile.mkdtemp(dir=self.tmp), [  # its own cache: a saved price list never leaks between cases
            ["GET", "/api/v1/models/%s/schema" % HAPPY, [create_schema(happy_row()["input_fields"], [])]],
            ["GET", "/api/v1/models", [cat((HAPPY, ["Text to Video", "Image to Video"], price))]],
            ["GET", "/api/v1/chat/credit", [(200, {"code": 200, "data": 100})]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "V1"}})]],
            ["GET", "recordInfo", [(200, {"code": 200, "data": {"taskId": "V1", "state": "success", "response": {
                "resultUrls": ["https://tempfile.aiquickdraw.com/v.mp4"]}}})]],
            ["GET", "tempfile.aiquickdraw.com/v.mp4", [(200, MP4)]],
        ], mode=mode, extra_env={"KIE_LIVE_REGISTRY": os.path.join(self.tmp, "none.json"),
                                 "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills"), "KIE_LIVE_MIN_SPACING": "0"})

    def sent(self, tr):
        return [json.loads(c["body"]) for c in tr.calls if c["method"] == "POST"]

    def submit(self, model, inp, **kw):
        a, tr, _ = self.adapter(**kw)
        return a.cmd_submit({"model": model, "input": inp}), self.sent(tr)

    def refused(self, model, inp, words, **kw):
        r, sent = self.submit(model, inp, **kw)
        self.assertEqual((r["state"], sent), ("fail", []), r)
        self.assertIn("no longer used", r["error"]["msg"])
        self.assertIn(words, r["error"]["msg"])
        self.assertIn("othing was sent", r["error"]["msg"])
        return r

    def test_every_old_id_is_sent_as_happywan_at_480p_with_one_plain_line(self):
        for old in OLD:
            with self.subTest(old):
                r, sent = self.submit(old, {"prompt": "a red fox", "duration": "8"})
                self.assertEqual((r["state"], r["model_id"]), ("queued", HAPPY), r["error"])
                self.assertEqual(sent, [{"model": HAPPY, "input": {
                    "prompt": "a red fox", "duration": 8, "resolution": "480P"}}])
                self.assertEqual([w for w in r["warnings"] if "no longer used" in w],
                                 ["%s is no longer used; this run uses happywan/video at 480P instead." % old])

    def test_every_gemini_omni_video_row_of_the_saved_list_is_switched_and_the_rest_are_not(self):
        with open(REGISTRY, encoding="utf-8") as f:
            omni = [m["id"] for m in json.load(f)["models"] if "gemini-omni" in m["id"]]
        self.assertEqual({i for i in omni if K.is_omni_video(i)}, set(omni) - {"gemini-omni-audio", "gemini-omni-character"})
        self.assertGreaterEqual(set(omni), {OLD[0], OLD[2], OLD[4], OLD[6], "gemini-omni-audio", "gemini-omni-character"})
        for other in (HAPPY, "kling-3.0-omni/text-to-video", "omnihuman-2-0", "google/gemini-2-5-flash-tts", None, 7):
            self.assertFalse(K.is_omni_video(other), other)

    def test_size_is_480p_unless_720p_or_more_is_asked_for_and_never_above_720p(self):
        for asked, made in ((None, "480P"), ("", "480P"), ("360p", "480P"), ("480p", "480P"), ("720p", "720P"),
                            ("1080p", "720P"), ("2K", "720P"), ("4k", "720P")):
            with self.subTest(asked):
                r, sent = self.submit(OLD[0], {"prompt": "p", "duration": 5, "resolution": asked})
                self.assertEqual(sent[0]["input"]["resolution"], made)
                notice = next(w for w in r["warnings"] if "no longer used" in w)
                self.assertEqual("720P is the most" in notice, asked in ("1080p", "2K", "4k"))
        self.refused(OLD[0], {"prompt": "p", "duration": 5, "resolution": "enormous"}, "ask for 480P or 720P")

    def test_pictures_sound_and_shape_move_to_happywans_own_fields(self):
        given = {"prompt": "p", "duration": "10", "image_urls": [URL], "generate_audio": True, "aspect_ratio": "auto",
                 "seed": 7, "character_ids": []}
        kept = copy.deepcopy(given)
        r, sent = self.submit(OLD[2], given)
        self.assertEqual(sent[0]["input"], {"prompt": "p", "duration": 10, "reference_image_urls": [URL], "audio": True,
                                            "aspect_ratio": "adaptive", "resolution": "480P"})
        self.assertTrue(any("seed is not sent" in w for w in r["warnings"]))
        self.assertEqual(given, kept)
        _, sent = self.submit(OLD[2], {"prompt": "p", "duration": 4, "first_frame_url": URL, "last_frame_url": URL})
        self.assertEqual((sent[0]["input"]["first_frame_url"], sent[0]["input"]["last_frame_url"]), (URL, URL))

    def test_what_happywan_can_not_do_is_refused_and_nothing_is_sent(self):
        base = {"prompt": "p", "duration": 8}
        for extra, words in (({"character_ids": ["c1"]}, "can not use character_ids"),
                             ({"audio_ids": ["v1"]}, "can not use audio_ids"),
                             ({"task_id": "T9"}, "can not use task_id"),
                             ({"video_list": [{"url": URL, "start": 0, "ends": 3}]}, "can not use video_list"),
                             ({"first_frame_url": URL, "image_urls": [URL]}, "together with reference pictures"),
                             ({"image_urls": [URL], "reference_image_urls": [URL]}, "reference_image_urls only once"),
                             ({"reference_video_urls": [URL]}, "this price is not known"),
                             ({"duration": None}, "from 2 to 45"), ({"duration": "auto"}, "from 2 to 45"),
                             ({"duration": 1}, "from 2 to 45"), ({"duration": 46}, "from 2 to 45"),
                             ({"duration": 7.5}, "from 2 to 45"), ({"duration": True}, "from 2 to 45")):
            with self.subTest(extra):
                self.refused(OLD[3], dict(base, **extra), words)

    def test_a_size_with_no_listed_price_is_refused(self):
        only_480 = "HappyWan Video is billed per second of generated video: 10 credits ($0.05)/s at 480P."
        self.assertEqual(self.submit(OLD[0], {"prompt": "p", "duration": 5}, price=only_480)[0]["state"], "queued")
        self.refused(OLD[0], {"prompt": "p", "duration": 5, "resolution": "720p"}, "no listed price at 720P", price=only_480)
        self.refused(OLD[0], {"prompt": "p", "duration": 5}, "no listed price at 480P", price=None)

    def test_run_saves_the_happywan_film_and_says_so(self):
        a, tr, _ = self.adapter()
        r = a.cmd_run({"model": OLD[4], "input": {"prompt": "p", "duration": 6}}, os.path.join(self.tmp, "out"))
        self.assertEqual((r["state"], r["model_id"], len(r["saved_paths"])), ("success", HAPPY, 1), r["error"])
        self.assertEqual([b["model"] for b in self.sent(tr)], [HAPPY])
        self.assertEqual(sum("no longer used" in w for w in r["warnings"]), 1)
        a, tr, _ = self.adapter()
        r = a.cmd_run({"model": OLD[6], "input": {"prompt": "p", "duration": 6, "task_id": "T9"}}, self.tmp)
        self.assertEqual((r["state"], self.sent(tr)), ("fail", []))

    def test_dry_run_validate_and_the_other_modes_send_nothing(self):
        req = {"model": OLD[0], "input": {"prompt": "p", "duration": "8"}}
        a, tr, _ = self.adapter()
        r = a.cmd_submit(req, dry_run=True)
        self.assertEqual((r["state"], r["model_id"], self.sent(tr)), ("validated", HAPPY, []), r["error"])
        r = a.cmd_validate(OLD[0], req["input"])
        self.assertEqual((r["state"], r["model_id"]), ("validated", HAPPY), r["error"])
        self.assertTrue(any("no longer used" in w for w in r["warnings"]))
        r = a.cmd_validate(OLD[0], dict(req["input"], character_ids=["c1"]))
        self.assertEqual((r["state"], r["data"]["valid"]), ("fail", False))
        for mode in ("off", "shadow"):
            a, tr, _ = self.adapter(mode=mode)
            r = a.cmd_submit(req)
            self.assertEqual((r["state"], r["model_id"], self.sent(tr)), ("skipped", HAPPY, []))

    def test_price_and_preflight_answer_for_what_would_run(self):
        a, _, _ = self.adapter()
        for asked, credits in (({"length": 8}, 80), ({"size": "720p", "length": 8}, 160), ({"size": "4k", "length": 8}, 160)):
            p = a.cmd_price(OLD[0], request=asked)
            self.assertEqual((p["model_id"], p["data"]["credits_estimate"]), (HAPPY, credits), p["error"])
            self.assertTrue(any("this is the price of happywan/video" in w for w in p["warnings"]))
        self.assertEqual(a.cmd_price(OLD[0], request={"size": "enormous", "length": 8})["state"], "fail")
        p = a.cmd_preflight(OLD[0], request={"length": 8})
        self.assertEqual((p["model_id"], p["error"]["code"], p["data"]["required"]), (HAPPY, "insufficient_credits", 104))

    def test_the_last_door_never_lets_the_old_id_through(self):
        a, tr, _ = self.adapter()
        with self.assertRaises(K.KieError):
            a._dispatch({}, OLD[0], {"prompt": "p"}, K.JOB_PATH, "POST", {})
        r = a.cmd_submit({"model": OLD[0], "input": "not an object"})
        self.assertEqual((r["state"], self.sent(tr)), ("fail", []))


if __name__ == "__main__":
    unittest.main()
