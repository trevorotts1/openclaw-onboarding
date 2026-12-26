"""F25-A1, F25-A2, F25-A5 and the Skill 6 boundary: names, failure branches, media copies and the look."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.adapters.skill06 import blocks, bridge  # noqa: E402
from ufa.adapters.skill06.guards import SUCCESS  # noqa: E402
from _world import PROBES, SEO, SKILL6_FOLDER, World  # noqa: E402

STYLE = "<style>.hero{color:#112233}</style>\n"
SMALL = STYLE + '<section id="hero"><h1>Evening class for solo owners</h1><p>Outline your book in one evening.</p></section>'


def recipe_ops(world):
    return [(a["operation"], a["inputs"]) for a in world.recipe_calls()]


class TestNamesAndPlainNames(unittest.TestCase):
    def test_every_funnel_page_and_form_call_carries_plain_names(self):
        with World() as w:
            w.seed_page_revision(SMALL)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            calls = recipe_ops(w)
            ops = [op for op, _ in calls]
            self.assertEqual(["funnels.create", "pages.install_code"], ops)
            for op, inputs in calls:
                self.assertIs(True, inputs["plain_names"], op)
                self.assertEqual("Evening class", inputs.get("container_name", "Evening class"))
                self.assertNotIn("ZHC", json.dumps(inputs))
            create = dict(calls)["funnels.create"]
            self.assertEqual(("Evening class", "Solo owners", "/solo"), (create["container_name"], create["page_name"], create["path"]))
            install = dict(calls)["pages.install_code"]
            self.assertEqual(("solo-b01", "Example Company", True), (install["code_id"], install["location_name"], install["plain_names"]))
            record = [r for r in w.fake.requests if r["op"] == "record_ids"]
            self.assertEqual(1, len(record))
            self.assertEqual(("funnel-1", "page-1"), (record[0]["args"]["funnel_id"], record[0]["args"]["page_id"]))

            # A form step carries plain_names true; a survey and a quiz do not.
            base = w.ask("convert_flow.form_step")
            for operation, wanted in (("forms.create", True), ("surveys.create", False), ("quizzes.create", False)):
                cmd = {**base, "inputs": {"operation": operation, "operation_inputs": {"name": "Class sign-up"}}}
                step = w.module.handle(cmd)
                self.assertEqual("done", step["state"], step["message"])
                sent = w.recipe_calls(operation)[-1]["inputs"]
                self.assertEqual(wanted, "plain_names" in sent, operation)
                if wanted:
                    self.assertIs(True, sent.get("plain_names"))

    def test_a_page_and_a_funnel_are_found_by_stored_id_not_by_a_name_prefix(self):
        with World() as w:
            w.seed_page_revision(SMALL)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            current = w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]
            self.assertEqual(("funnel-1", "page-1"), (current["funnel_id"], current["page_id"]))
            # A second page in the same funnel: found by its stored id; Skill 6 gets the stored exact name.
            w.seed_page_revision(SMALL, page_key="creators", version="A")
            second = w.module.handle(w.install_ask(page_key="creators", funnel_id="funnel-1", funnel_name=None, page_name="Creators"))
            self.assertEqual("done", second["state"], second["message"])
            add = w.recipe_calls("funnels.add_page")[-1]["inputs"]
            self.assertEqual("Evening class", add["container_name"])
            # The created ids were recorded through Skill 6's own handoff, once per created page.
            self.assertEqual(2, len([r for r in w.fake.requests if r["op"] == "record_ids"]))
            # A change on the stored page id opens that page by its id, never by a name.
            w.fake.requests.clear()
            w.seed_page_revision(SMALL, page_key="creators", version="A", revision=2)
            update = w.module.handle(w.install_ask(page_key="creators", revision=2, page_id="page-2", funnel_name=None))
            self.assertEqual("done", update["state"], update["message"])
            self.assertEqual("funnels.add_page" in [op for op, _ in recipe_ops(w)], False)
            update_calls = w.recipe_calls("pages.install_code")
            self.assertEqual(0, len(update_calls), "the block whose hash did not change is not sent again")

    def test_the_pages_own_funnel_step_is_kept_as_skill6_read_it_and_never_guessed(self):
        def install(w):
            w.seed_page_revision(SMALL)
            done = w.module.handle(w.install_ask())
            self.assertEqual("done", done["state"], done["message"])
            return done["message"], w.store.get("client-a", "funnel_step", "run-a:solo")
        with World() as w:
            message, kept = install(w)
            self.assertEqual({"step_id": "step-1", "page_name": "Solo owners"}, kept["body"])
            self.assertNotIn("could not be read", message)
        with World() as w:
            w.fake.page_step = {"step_id": None, "page_name": "Solo owners"}
            message, kept = install(w)
            self.assertIsNone(kept)
            self.assertIn("no test can start on it", message)

    def test_a_form_step_with_an_activation_block_is_refused_before_any_skill6_call(self):
        with World() as w:
            base = w.ask("convert_flow.form_step")
            cmd = {**base, "inputs": {"operation": "forms.configure", "operation_inputs": {"auth_activation": {"expected_builder_title": "x"}}}}
            res = w.module.handle(cmd)
            self.assertEqual(("refused", "not_authorized"), (res["state"], res["failure_code"]))
            self.assertEqual([], [r for r in w.fake.requests if r["op"] == "run_recipe"])

    def test_plain_names_on_a_survey_or_quiz_is_refused(self):
        with World() as w:
            base = w.ask("convert_flow.form_step")
            cmd = {**base, "inputs": {"operation": "quizzes.create", "operation_inputs": {"name": "Quiz", "plain_names": True}}}
            res = w.module.handle(cmd)
            self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]))
            self.assertEqual([], [r for r in w.fake.requests if r["op"] == "run_recipe"])


class TestProbeLaneConversion(unittest.TestCase):
    def test_a_raw_child_probe_is_converted_before_run_recipe_and_selects_the_playwright_lane(self):
        with World(probes=None) as w:
            w.seed_page_revision(SMALL)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("funnels.create")
            self.assertEqual(1, len(calls))
            received = calls[0]["probes"]
            self.assertEqual({"playwright": {"available": True},
                              "openclaw_extension": {"available": False, "current": False},
                              "agent_browser": {"available": False},
                              "computer_use": {"available": False, "enabled": False}}, received["lanes"])
            self.assertNotIn("playwright_direct", received["lanes"], "raw lane names are converted before run_recipe")
            self.assertEqual(1, len([r for r in w.fake.requests if r["op"] == "probe"]), "the probe is asked once")
            route = w.module.bridge._skill6_route()
            self.assertEqual("playwright", route.decide("pages.install_code", "location-a", received)["lane"])
            raw_only = {"api_capabilities": {}, "recorded_profiles": [],
                        "lanes": {"playwright_direct": {"available": True}}}
            self.assertEqual("STOP_NO_LANE", route.decide("pages.install_code", "location-a", raw_only)["lane"],
                             "Skill 6's lane order recognises no raw lane name")


class TestFailureBranches(unittest.TestCase):
    CASES = [("STOP_AUTH", "not_authorized", "after_owner"),
             ("STOP_AUTH_CONTEXT", "not_authorized", "after_owner"),
             ("STOP_INVALID_INPUT", "invalid_input", "never"),
             ("NEEDS_BROWSER_RECOVERY", "provider_refused", "after_reconcile"),
             ("HANDOFF_REQUIRED", "provider_refused", "after_reconcile"),
             ("STOP_NO_LANE", "provider_refused", "after_reconcile"),
             ("CAPTURED_SCRIPT_ROUTE_REQUIRED", "provider_refused", "after_reconcile"),
             ("NEEDS_VERIFICATION", "check_failed", "after_reconcile")]

    def test_every_skill6_failure_branch_is_reported_with_a_recovery_never_done(self):
        for status, code, retry in self.CASES:
            with self.subTest(status=status), World() as w:
                w.fake.fail_operations["funnels.create"] = (status, "planted reason")
                w.seed_page_revision(SMALL)
                res = w.module.handle(w.install_ask())
                self.assertIn(res["state"], ("failed", "refused"), res)
                records.check("result", res)
                self.assertEqual((code, retry), (res["failure_code"], res["retry"]))
                self.assertTrue(res["recovery_action"])
                self.assertNotIn("done", res["state"])
                self.assertEqual([], [r for r in w.fake.requests if r["op"] == "publish_page"])

    def test_an_ok_wrapper_around_a_failed_inner_result_is_a_failure(self):
        # A plain "ok" already stops at the wrapper check; only Skill 6's own SUCCESS words reach the inner check.
        for wrapper, detail in [("ok", "(ok)")] + [(word, "(failed: x)") for word in SUCCESS]:
            answer = {"status": wrapper, "result": {"status": "failed", "reason": "x"}}
            with self.subTest(wrapper=wrapper), World() as w, \
                    mock.patch.object(w.module.bridge, "run_recipe", return_value=answer) as sent:
                w.seed_page_revision(SMALL)
                with self.assertRaises(bridge.Skill6CallError) as caught:
                    w.module._install(w.install_ask(), records.time_text(w.now()))
                self.assertEqual(("failed", "provider_refused"), (caught.exception.state, caught.exception.failure_code))
                self.assertIn(detail, caught.exception.message)
                sent.assert_called_once()
                for kind in ("skill06_install", "skill06_current"):
                    self.assertEqual([], w.store.find("client-a", kind, run_id="run-a"), kind)

    def test_a_child_that_never_answers_is_unknown_and_is_never_called_done(self):
        with World(world="no_answer") as w:
            w.seed_page_revision(SMALL)
            res = w.module.handle(w.install_ask())
            self.assertEqual(("unknown", "after_reconcile"), (res["state"], res["retry"]))

    def test_lane_order_and_named_session_are_skill6_own(self):
        route = (SKILL6_FOLDER / "tools" / "playwright_recipes" / "route.py").read_text(encoding="utf-8")
        order = "for lane in ('playwright','openclaw_extension','agent_browser','computer_use'):"
        self.assertIn(order, route, "Skill 6's shipped lane order decides the lane")
        runner = (SKILL6_FOLDER / "tools" / "playwright_recipes" / "skill6_playwright.py").read_text(encoding="utf-8")
        self.assertIn("PlaywrightSession(session='skill6-'+job['location_id'])", runner)
        self.assertIn("with PlaywrightSession(session='skill6-'+job['location_id']) as managed:", runner)
        child = bridge._CHILD
        self.assertNotIn("executors=", child)
        self.assertNotIn("page=", child)
        self.assertIn('host.run_recipe(args["operation"], args["inputs"], args["probes"], args["evidence_root"]', child)
        with World() as w:
            w.seed_page_revision(SMALL)
            self.assertEqual("done", w.module.handle(w.install_ask())["state"])
            entered = w.recipe_calls("funnels.create")[0]
            self.assertEqual(PROBES, entered["probes"])
            self.assertEqual({"operation", "inputs", "probes", "evidence_root", "input_dir"}, set(entered))


class TestMediaAndLook(unittest.TestCase):
    def _image_map(self, w):
        rows = []
        for name, payload in (("hero", b"\x89PNG\r\n\x1a\nhero-web"), ("photo", b"\x89PNG\r\n\x1a\nphoto-web")):
            relative = f"image-generation-qc/web/{name}-mobile.webp"
            w.host.keep_file("client-a", "run-a", relative, payload)
            rows.append({"device": "mobile", "format": "webp", "file": relative, "width": 10, "height": 10,
                         "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(), "made_from": "0" * 64})
        keep = {"device": "desktop", "format": "webp", "file": "image-generation-qc/web/hero-desktop.webp",
                "width": 20, "height": 10, "bytes": 5, "sha256": "1" * 64, "made_from": "0" * 64,
                "ghl_media_url": "https://media.example.com/already.webp"}
        image_map = {"images": [{"id": "Image-01", "derivatives": rows}, {"id": "Image-02", "derivatives": [keep]}]}
        w.host.keep_file("client-a", "run-a", "image-map-upload/image-map.json",
                         (json.dumps(image_map) + "\n").encode("utf-8"))
        return image_map

    def test_small_web_copies_are_sent_to_convert_and_flow_media_and_addresses_are_written(self):
        with World() as w:
            w.seed_page_revision(SMALL)
            self._image_map(w)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual(2, len(w.fake.uploads))
            sent = {u["name"]: u for u in w.fake.uploads}
            self.assertEqual({"hero-mobile.webp", "photo-mobile.webp"}, set(sent))
            for u in w.fake.uploads:
                self.assertEqual(("client-a", "run-a", "location-a"), ("client-a", "run-a", u["location_id"]))
            updated = json.loads(w.host.fetch_file("client-a", "run-a", "image-map-upload/image-map.json"))
            rows = updated["images"][0]["derivatives"]
            self.assertEqual("https://media.example.com/hero-mobile.webp", rows[0]["ghl_media_url"])
            self.assertEqual("https://media.example.com/photo-mobile.webp", rows[1]["ghl_media_url"])
            self.assertEqual("https://media.example.com/already.webp", updated["images"][1]["derivatives"][0]["ghl_media_url"])
            self.assertEqual(["image-generation-qc/web/hero-mobile.webp", "image-generation-qc/web/photo-mobile.webp"],
                             [u["path"] for u in w.fake.uploads])

    def test_a_picture_for_another_location_is_refused_with_no_request_and_the_own_location_still_works(self):
        # Skill 6's real upload code in the real child; only the network is played.
        played = ("import io, urllib.request\n"
                  "def served(request, timeout=None):\n"
                  "    assert request.get_header('User-agent'), 'Convert & Flow refuses a request under the name of Python itself (1010)'\n"
                  "    open('sent', 'ab').write(request.data)\n"
                  "    answer = io.BytesIO(b'{\"fileId\": \"file-1\", \"url\": \"https://media.example.com/file-1\"}')\n"
                  "    answer.getcode = lambda: 200\n"
                  "    return answer\n"
                  "urllib.request.urlopen = served\n")
        child_text = bridge._CHILD.replace("_open_keyed = _safe_http().open_keyed", "_open_keyed = served")
        child_text = child_text.replace("    import ghl_media\n", "    import ghl_media; ghl_media._open_keyed = served\n")
        for name, picture in (("a.png", b"\x89PNG\r\n\x1a\npicture"), ("a.jpg", b"\xff\xd8\xffpicture" + b"0" * 12)):
            for setting in ("GOHIGHLEVEL_LOCATION_ID", "GHL_LOCATION_ID"):
                with self.subTest(name=name, setting=setting), tempfile.TemporaryDirectory() as folder:
                    (Path(folder) / name).write_bytes(picture)

                    def upload(location_id):
                        child = subprocess.run([sys.executable, "-c", played + child_text], cwd=folder, capture_output=True, text=True, timeout=120,
                                               env={"PATH": os.environ["PATH"], "HOME": folder, "GOHIGHLEVEL_API_KEY": "played " * 6, setting: "location-a"},
                                               input=json.dumps({"skill_folder": str(SKILL6_FOLDER), "op": "upload_media",
                                                                 "args": {"path": name, "location_id": location_id, "name": name}}))
                        self.assertEqual(0, child.returncode, child.stderr)
                        return json.loads(child.stdout.splitlines()[-1])
                    refused = upload("location-b")
                    self.assertEqual((False, "the media setting belongs to another location"), (refused["ok"], refused.get("message")))
                    self.assertFalse((Path(folder) / "sent").exists(), "no request left the machine")
                    self.assertEqual({"ok": True, "value": {"url": "https://media.example.com/file-1", "fileId": "file-1"}}, upload("location-a"))
                    self.assertIn(b"location-a", (Path(folder) / "sent").read_bytes())

    def test_keywords_skill_6_would_refuse_are_refused_before_a_page_is_made(self):
        for keywords in (["evening class", "solo owners"], ["evening class", "Evening Class", "solo owners"], ["evening class", "solo owners", "baking"]):
            with self.subTest(keywords=keywords), World() as w:
                w.seed_page_revision(SMALL)
                ask = w.install_ask()
                ask["inputs"]["seo"] = {**ask["inputs"]["seo"], "keywords": keywords}
                res = w.module.handle(ask)
                self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]))
                self.assertIn("three different search keywords", res["message"])
                self.assertEqual([], recipe_ops(w), "no empty page is left in the account")
        for long in ({"title": "t" * 71}, {"description": "d" * 156}):
            with self.subTest(long=list(long)), World() as w:
                w.seed_page_revision(SMALL)
                ask = w.install_ask()
                ask["inputs"]["seo"] = {**ask["inputs"]["seo"], **long}
                res = w.module.handle(ask)
                self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]))
                self.assertEqual([], recipe_ops(w), "no empty page is left in the account")

    def test_a_design_system_2_page_without_its_image_map_is_not_installed_copies_missing(self):
        with World() as w:
            w.seed_page_revision(SMALL)
            (w.folder / "runs" / "client-a" / "run-a" / "image-map-upload" / "image-map.json").unlink()
            res = w.module.handle(w.install_ask())
            self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
            self.assertIn("image map", res["message"])
            self.assertEqual([], [r for r in w.fake.requests if r["op"] != "funnel"], "the funnel was read, nothing was written")

    def test_a_web_copy_that_does_not_match_its_hash_is_refused_before_anything_is_installed(self):
        with World() as w:
            w.seed_page_revision(SMALL)
            self._image_map(w)
            w.host.keep_file("client-a", "run-a", "image-generation-qc/web/hero-mobile.webp", b"tampered-web")
            res = w.module.handle(w.install_ask())
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertIn("does not match its hash", res["message"])
            self.assertEqual([], w.fake.uploads)
            self.assertEqual([], w.recipe_calls())
            self.assertEqual([], [r for r in w.fake.requests if r["op"] != "funnel"], "the funnel was read, nothing was written")

    def test_a_design_system_2_revision_with_no_passing_look_receipt_is_not_installed(self):
        for look in ("missing", "failed"):
            with self.subTest(look=look), World() as w:
                w.seed_page_revision(SMALL, look=look)
                res = w.module.handle(w.install_ask())
                self.assertEqual("refused", res["state"])
                self.assertEqual("missing_prerequisite", res["failure_code"])
                self.assertIn("look", res["message"].lower())
                self.assertEqual([], w.fake.requests, "no Skill 6 call and no look before the gate passes")

    def test_a_design_system_1_revision_needs_no_look_receipt(self):
        with World() as w:
            w.seed_page_revision(SMALL, design_system=1, look=None)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual([], w.skill71.handled)

    def test_the_two_live_pictures_are_scored_by_the_look_and_a_fail_is_never_hidden(self):
        failing = stand_ins.ModuleStandIn("skill71", outputs={"page.check": {
            "page_key": "solo", "version": "A", "revision": 1, "passed": False,
            "failing_lines": ["line 4: no clear focal point", "line 11: the promise is not clear in five seconds"],
            "look_receipt": contract_tests.shape("look_receipt", status="failed", average=7.5,
                                                 failing_lines=["line 4: no clear focal point",
                                                                "line 11: the promise is not clear in five seconds"],
                                                 automatic_fails=[])}})
        with World(skill71=failing) as w:
            w.seed_page_revision(SMALL)
            res = w.module.handle(w.install_ask())
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertIn("line 4: no clear focal point", res["message"])
            self.assertIn("look", res["message"].lower())
            self.assertTrue(res["recovery_action"])
            self.assertEqual(1, len(failing.handled))
            look = failing.handled[0]
            self.assertEqual(("page.check", True, True), (look["action"], look["inputs"]["with_look"], look["inputs"]["look_only"]))
            self.assertIsNone(w.store.get("client-a", "skill06_current", "run-a:solo:A"),
                              "a failed live look is not stored as a passed install")

    def test_a_passing_live_look_is_asked_with_the_revision(self):
        with World() as w:
            w.seed_page_revision(SMALL)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            self.assertEqual(1, len(w.skill71.handled))
            look = w.skill71.handled[0]
            self.assertEqual({"page_key": "solo", "version": "A", "revision": 1, "with_look": True, "look_only": True},
                             look["inputs"])
            self.assertEqual("page.check", look["action"])
            stored = w.store.get("client-a", "skill06_current", "run-a:solo:A")["body"]
            self.assertEqual([{"view": "phone", "file": stored["pictures"][0]["file"]},
                              {"view": "desktop", "file": stored["pictures"][1]["file"]}], res["details"]["pictures"])


class TestOtherCallersUnchanged(unittest.TestCase):
    def test_skill6_method_file_is_byte_identical_and_its_classifier_answers_the_same(self):
        method_file = SKILL6_FOLDER / "tools" / "ghl_method.py"
        self.assertEqual("32e7a81fb69f7f3956b009bc61efbaaa18789a23fabd865554fdf30076705660",
                         hashlib.sha256(method_file.read_bytes()).hexdigest())
        import importlib.util
        from ufa.adapters.skill06.guards import classify_with_skill6
        spec = importlib.util.spec_from_file_location("f25_outside_ghl_method", str(method_file))
        outside = importlib.util.module_from_spec(spec)
        sys.modules["f25_outside_ghl_method"] = outside
        spec.loader.exec_module(outside)
        with World() as w:
            for planted in (SMALL,
                            STYLE + '<section id="hero"><h1>Outline your book</h1><script src="https://cdn.example.com/react.production.min.js"></script></section>'):
                answer = outside.classify_page_from_html(planted, max_direct_bytes=10 ** 12)
                direct = classify_with_skill6(w.host, planted, 10 ** 12)
                expected = "direct" if "react" not in planted else "vercel_embed"
                self.assertEqual(expected, answer.method.value)
                self.assertEqual({"method": answer.method.value, "score": answer.score,
                                  "signals": [dict(s) for s in answer.signals], "reason": answer.reason}, direct)

    def test_the_adapter_source_never_names_an_outside_host_call(self):
        text = ""
        for path in (ENGINE / "ufa" / "adapters" / "skill06").glob("*.py"):
            text += path.read_text(encoding="utf-8")
        for banned in ("install_embed", "build_manifest", "ghl_vercel"):
            self.assertNotIn(banned, text)


if __name__ == "__main__":
    unittest.main()
