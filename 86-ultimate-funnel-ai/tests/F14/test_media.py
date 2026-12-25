"""F14-A1, F14-A2, F14-A3 and the frozen `media` contract test."""
import ast
import base64
import contextlib
import hashlib
import http.server
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, validate  # noqa: E402
from ufa.adapters.media import library as media_library, media_upload, quality  # noqa: E402
from ufa.adapters.media.library import Media  # noqa: E402

# A real 1x1 PNG header and body; two fixtures differ only after the picture.
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f"
       b"\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00"
       b"\x00\x00IEND\xaeB`\x82")
FILE = "runs/run-a/pictures/ad-1.png"
FILE_BYTES = PNG + b"one"
SHA = hashlib.sha256(FILE_BYTES).hexdigest()
SETTINGS = {"GOHIGHLEVEL_API_KEY": "fixture-token-not-a-secret", "GOHIGHLEVEL_LOCATION_ID": "location-a",
            "MODEL_API_KEY": "fixture-model-key"}


class MediaHost(stand_ins.OpenClawHostStandIn):
    """The host interface with an in-memory workspace and a scripted child."""

    def __init__(self, *, files=None, child=None, settings=None, skills=None):
        self.files = dict({("client-a", "run-a", FILE): FILE_BYTES} if files is None else files)
        super().__init__(".", settings=dict(SETTINGS if settings is None else settings),
                         skills={6: "skills/06-ghl-install-pages"} if skills is None else skills, child=child)

    def fetch_file(self, client_id, run_id, path):
        try:
            return self.files[(client_id, run_id, path)]
        except KeyError:
            raise stand_ins.NotAvailable(f"{path!r} is not a file of this run") from None

    def run_folder(self, client_id, run_id):
        return f"runs/{client_id}/{run_id}"


class FixedAccess:
    def __init__(self, binding):
        self.binding_record = binding

    def binding(self, client_id, binding_id):
        return dict(self.binding_record) if self.binding_record is not None else None


def good_review_for(req, **over):
    review = {
        "review_id": "review-1",
        "reviewer_session": "session-reviewer-1",
        "reviewer_model": "reviewer-model",
        "author_model": req.get("author_model"),
        "author_session": req.get("author_session"),
        "independent_review": True,
        "reviewed_sha256": req.get("sha256"),
        "pass": True,
        "average": 9.1,
        "triggered_autofails": [],
        "overlay_seen": req.get("expected_overlay") if req.get("expected_overlay") is not None else "",
        "scores": {"brief": 9.1},
        "notes": [],
    }
    review.update(over)
    return review


def good_upload_for(req, **over):
    data = base64.b64decode(req["image_b64"])
    result = {
        "ok": True,
        "fileId": "media-1",
        "url": "https://media.example.com/ad-1.png",
        "http": 200,
        "name": req.get("name"),
        "folder": {"id": "folder-1", "name": req.get("folder_name"), "mode": "folders"},
        "liveness": {"live": True, "http": 200, "bytes": len(data), "content_type": "image/png",
                     "format": "png", "decodes": True, "width": 1, "height": 1, "sha256": req.get("sha256")},
    }
    result.update(over)
    return result


class ScriptedChild:
    """Answers the review and upload helpers without running a process or touching a network."""

    def __init__(self, *, review=None, upload=None, review_world="ok", upload_world="ok"):
        self.calls, self.review, self.upload = [], review, upload
        self.review_world, self.upload_world = review_world, upload_world

    def reply(self, world, function, request, default):
        if world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if world == "refuses":
            return {"exit_code": 1, "output": json.dumps({"ok": False, "error_code": "provider_refused",
                                                          "error": "the provider refused it"}),
                    "error_output": "", "timed_out": False}
        value = function(request) if callable(function) else function
        if value is None:
            value = default(request)
        code, payload = value if isinstance(value, tuple) else (0, value)
        return {"exit_code": code, "output": json.dumps(payload), "error_output": "", "timed_out": False}

    def __call__(self, argv, environment, folder, input_text, timeout_seconds):
        request = json.loads(input_text)
        self.calls.append({"script": Path(argv[-1]).name, "argv": list(argv),
                           "env_names": sorted(environment), "request": request, "folder": folder})
        if request.get("operation") == "review":
            return self.reply(self.review_world, self.review, request, good_review_for)
        if request.get("operation") == "store":
            return self.reply(self.upload_world, self.upload, request, good_upload_for)
        return {"exit_code": 1, "output": json.dumps({"error_code": "invalid_input", "error": "unknown operation"}),
                "error_output": "", "timed_out": False}


def command_for(**changes):
    command = contract_tests.command("picture.store")
    command["inputs"] = {**command["inputs"], "sha256": SHA}
    command["inputs"].update(changes.pop("inputs", {}))
    command.update(changes)
    return command


def build(*, child=None, files=None, access=None, models=None, settings=None, skills=None, clock=None,
          producer_session="producer-session-1"):
    clock = clock or stand_ins.Clock()
    child = child or ScriptedChild()
    host = MediaHost(files=files, child=child, settings=settings, skills=skills)
    store = stand_ins.StoreStandIn(host=host, now=clock)
    access = access if access is not None else stand_ins.ModuleStandIn("access")
    models = models if models is not None else stand_ins.ModelsStandIn(host)
    media = Media(host=host, store=store, access=access, models=models, now=clock, producer_session=producer_session)
    return media, host, store, clock, child


class MediaCase(unittest.TestCase):
    def setUp(self):
        self.media, self.host, self.store, self.clock, self.child = build()

    def uploads(self):
        return [call for call in self.child.calls if call["script"] == "media_upload.py"]

    def reviews(self):
        return [call for call in self.child.calls if call["script"] == "media_review.py"]

    def records_of(self, client_id="client-a"):
        return self.store.find(client_id, media_library.RECORD_KIND, run_id="run-a")


class TestMediaContract(contract_tests.CONTRACT_TESTS["media"], unittest.TestCase):
    def make(self, world):
        child = ScriptedChild(upload_world={"works": "ok", "refuses": "refuses", "no_answer": "no_answer"}[world])
        media, *_ = build(child=child)
        return media

    def ask(self, name, **changes):
        """The frozen example's digest is 64 zeros; this is the real one of the file `make` gives the host."""
        asked = super().ask(name, **changes)
        asked["inputs"]["sha256"] = SHA
        return asked


class TestA1NoShortcutNoApprovalOnScore(MediaCase):
    """F14-A1"""

    def test_a_browser_upload_input_is_refused_before_anything_runs(self):
        for extra in ({"browser_upload": True}, {"route": "browser"}, {"transport": "browser"}):
            with self.assertRaises(records.ContractError):
                self.media.handle(command_for(inputs=extra))
        self.assertEqual([], self.child.calls)

    def test_only_the_api_helpers_are_called_and_the_transport_is_api(self):
        result = self.media.handle(command_for())
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["media_review.py", "media_upload.py"], [call["script"] for call in self.child.calls])
        self.assertEqual([], [call for call in self.child.calls if "browser" in " ".join(call["argv"]).lower()
                              or "playwright" in " ".join(call["argv"]).lower()])
        upload = self.uploads()[0]
        self.assertEqual(["GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID"], upload["env_names"])
        self.assertTrue(upload["request"]["ghl_tools"].endswith("/tools"))
        body = self.records_of()[0]["body"]
        self.assertEqual("api", body["transport"])
        self.assertEqual("folders", body["folder"]["mode"])

    def test_helpers_import_no_browser(self):
        base = Path(media_library.__file__).resolve().parent
        for name in ("library.py", "media_review.py", "media_upload.py"):
            tree = ast.parse((base / name).read_text(encoding="utf-8"))
            imported = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported += [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.append(node.module)
            self.assertEqual([], [mod for mod in imported if any(word in mod.lower()
                                                                 for word in ("playwright", "selenium", "browser"))], name)

    def test_a_score_alone_is_not_a_review(self):
        for review in ({"average": 9.8}, {"pass": True, "average": 9.8}, {"pass": True, "average": 9.8,
                                                                         "triggered_autofails": []}):
            media, host, store, clock, child = build(child=ScriptedChild(review=lambda req, r=review: dict(r)))
            result = media.handle(command_for())
            self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]), review)
            self.assertIn("Missing independent vision review", result["message"])
            self.assertEqual([], [call for call in child.calls if call["script"] == "media_upload.py"])
            self.assertEqual([], store.find("client-a", media_library.RECORD_KIND, run_id="run-a"))

    def test_an_automatic_fail_or_low_average_refuses_even_with_a_high_average(self):
        cases = (
            {"triggered_autofails": ["AF-G1"]},
            {"average": 8.4},
            {"pass": False},
        )
        for over in cases:
            media, host, store, clock, child = build(child=ScriptedChild(review=lambda req, o=over: good_review_for(req, **o)))
            result = media.handle(command_for())
            self.assertEqual(("refused", "check_failed"), (result["state"], result["failure_code"]), over)
            self.assertEqual([], [call for call in child.calls if call["script"] == "media_upload.py"])
            self.assertEqual([], store.find("client-a", media_library.RECORD_KIND, run_id="run-a"))

    def test_the_reviewer_cannot_be_the_picture_model_or_session(self):
        cases = (
            {"reviewer_model": "writer-model"},
            {"reviewer_session": "producer-session-1", "author_session": "producer-session-1"},
            {"independent_review": False},
        )
        for over in cases:
            media, host, store, clock, child = build(child=ScriptedChild(review=lambda req, o=over: good_review_for(req, **o)))
            result = media.handle(command_for())
            self.assertEqual(("refused", "check_failed"), (result["state"], result["failure_code"]), over)
            self.assertEqual([], [call for call in child.calls if call["script"] == "media_upload.py"])


class TestA2FailurePaths(MediaCase):
    """F14-A2"""

    def plant_creative(self, overlay="Outline it tonight"):
        creative = contract_tests.example("creative", creative_id="creative-1", overlay=overlay, image=None)
        self.store.put("creative", creative)
        return creative

    def test_misspelled_overlay_is_refused(self):
        self.plant_creative("Outline it tonight")
        self.child.review = lambda req: good_review_for(req, overlay_seen="Outline it tonite")
        result = self.media.handle(command_for())
        self.assertEqual(("refused", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("overlay", result["message"])
        self.assertEqual([], self.uploads())

    def test_the_exact_overlay_passes_and_is_attached(self):
        self.plant_creative("Outline it tonight")
        result = self.media.handle(command_for())
        self.assertEqual("done", result["state"], result["message"])
        body = self.records_of()[-1]["body"]
        self.assertEqual("Outline it tonight", body["image_qc"]["overlay_expected"])
        self.assertEqual("Outline it tonight", body["image_qc"]["overlay_seen"])

    def test_wrong_client_binding_is_refused(self):
        binding = contract_tests.example("binding")
        for changed in ({"client_id": "client-b"}, {"location_id": "location-b"}, {"workspace_id": "workspace-b"}):
            media, host, store, clock, child = build(access=FixedAccess(dict(binding, **changed)))
            result = media.handle(command_for())
            self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), changed)
            self.assertEqual([], child.calls)
            self.assertEqual([], store.find("client-a", media_library.RECORD_KIND, run_id="run-a"))

    def test_a_missing_or_other_binding_is_refused(self):
        media, host, store, clock, child = build(access=FixedAccess(None))
        self.assertEqual("not_authorized", media.handle(command_for())["failure_code"])
        media, host, store, clock, child = build()
        self.assertEqual("not_authorized", media.handle(command_for(binding_id="binding-other"))["failure_code"])
        self.assertEqual([], child.calls)

    def test_a_media_account_of_another_location_is_refused(self):
        child = ScriptedChild(upload=lambda req: (1, {"ok": False, "error_code": "location_mismatch",
                                                      "error": "the media setting belongs to another location"}))
        media, host, store, clock, child = build(child=child)
        result = media.handle(command_for())
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("another location", result["message"])
        self.assertEqual([], store.find("client-a", media_library.RECORD_KIND, run_id="run-a"))

    def test_a_file_of_another_client_or_run_is_refused(self):
        for files in ({}, {("client-b", "run-a", FILE): FILE_BYTES}, {("client-a", "run-b", FILE): FILE_BYTES}):
            media, host, store, clock, child = build(files=files)
            result = media.handle(command_for())
            self.assertEqual("refused", result["state"])
            self.assertIn("own campaign folder", result["message"])
            self.assertEqual([], child.calls)
        other = command_for(client_id="client-b", binding_id="binding-a", target={"kind": "picture", "id": "media-1"})
        result = self.media.handle(other)
        self.assertEqual("refused", result["state"])
        self.assertEqual([], self.child.calls)

    def test_invalid_rights_are_refused(self):
        cases = (
            ("unknown", "Square feed ad"),
            ("not licensed", "Square feed ad"),
            ("Made for another client", "Square feed ad"),
            ("Made for this client; placements: Email only", "Square feed ad"),
            ("Made for this client", "unknown"),
        )
        for rights, placement in cases:
            media, host, store, clock, child = build()
            result = media.handle(command_for(inputs={"usage_rights": rights, "placement": placement}))
            self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), (rights, placement))
            self.assertIn("Usage rights refused", result["message"])
            self.assertEqual([], child.calls)
            self.assertEqual([], store.find("client-a", media_library.RECORD_KIND, run_id="run-a"))

    def test_a_second_placement_outside_the_stored_rights_is_not_reused(self):
        counter = {"n": 0}

        def numbered_upload(req):
            counter["n"] += 1
            n = counter["n"]
            return good_upload_for(req, fileId=f"media-{n}", url=f"https://media.example.com/ad-{n}.png")

        media, host, store, clock, child = build(child=ScriptedChild(upload=numbered_upload))
        first = media.handle(command_for(inputs={"usage_rights": "Made for this client; placements: Square feed ad",
                                                 "placement": "Square feed ad"}))
        self.assertEqual("done", first["state"], first["message"])
        second = media.handle(command_for(command_id="command-2", request_key="request-2",
                                          inputs={"usage_rights": "Made for this client", "placement": "Email only"}))
        self.assertEqual("done", second["state"], second["message"])
        self.assertNotEqual(first["details"]["picture"], second["details"]["picture"])
        self.assertEqual("media-2", second["details"]["picture"]["media_id"])
        self.assertEqual(["media_review.py", "media_upload.py", "media_review.py", "media_upload.py"],
                         [call["script"] for call in child.calls])
        self.assertEqual(2, len(store.find("client-a", media_library.RECORD_KIND)))

    def test_missing_review_is_refused(self):
        for review in ({}, (1, {"ok": False, "error_code": "review_unavailable", "error": "no reviewer could see the picture"})):
            media, host, store, clock, child = build(child=ScriptedChild(review=lambda req, r=review: r))
            result = media.handle(command_for())
            self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]), review)
            self.assertIn("Missing independent vision review", result["message"])
            self.assertEqual([], [call for call in child.calls if call["script"] == "media_upload.py"])

    def test_a_broken_link_is_refused_and_a_retry_is_not_sent_again(self):
        broken = {"live": False, "http": 404, "bytes": 0, "content_type": None,
                  "format": None, "decodes": False, "width": None, "height": None, "sha256": None}
        child = ScriptedChild(upload=lambda req: good_upload_for(req, liveness=broken))
        media, host, store, clock, child = build(child=child)
        result = media.handle(command_for())
        self.assertEqual(("failed", "check_failed", "after_reconcile"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertIn("could not be verified", result["message"])
        self.assertEqual([], result.get("pictures", []))
        self.assertEqual(["unverified"], [r["body"]["state"] for r in store.find("client-a", media_library.RECORD_KIND, run_id="run-a")])
        again = media.handle(command_for(command_id="command-2", request_key="request-2"))
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (again["state"], again["failure_code"], again["retry"]))
        self.assertEqual(1, len([call for call in child.calls if call["script"] == "media_upload.py"]))

    def test_a_hosted_digest_that_differs_from_the_local_file_is_refused(self):
        def wrong_digest(req):
            answer = good_upload_for(req)
            answer["liveness"]["sha256"] = "b" * 64
            return answer

        media, host, store, clock, child = build(child=ScriptedChild(upload=wrong_digest))
        result = media.handle(command_for())
        self.assertEqual(("failed", "check_failed", "after_reconcile"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertIn("could not be verified", result["message"])
        self.assertEqual([], result.get("pictures", []))
        self.assertEqual({}, result["details"])
        record = store.find("client-a", media_library.RECORD_KIND, run_id="run-a")[0]
        self.assertEqual("unverified", record["body"]["state"])
        self.assertIsNone(record["body"]["picture"])

    def test_a_non_https_address_is_refused(self):
        child = ScriptedChild(upload=lambda req: good_upload_for(req, url="http://media.example.com/ad-1.png"))
        media, host, store, clock, child = build(child=child)
        result = media.handle(command_for())
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("https", result["message"])

    def test_a_digest_mismatch_is_refused(self):
        result = self.media.handle(command_for(inputs={"sha256": "a" * 64}))
        self.assertEqual(("refused", "check_failed", "after_fresh_diff"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertIn("digest", result["message"])
        self.assertEqual([], self.child.calls)

    def test_zero_digest_is_not_a_pass(self):
        self.assertIsNotNone(quality.digest_problem("0" * 64, SHA))
        result = self.media.handle(command_for(inputs={"sha256": "0" * 64}))
        self.assertEqual(("refused", "check_failed", "after_fresh_diff"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], self.child.calls)

    def test_a_zero_digest_on_the_creative_is_not_a_pass(self):
        image = {**contract_tests.example("creative")["image"], "sha256": "0" * 64}
        self.store.put("creative", contract_tests.example("creative", creative_id="creative-1", image=image))
        result = self.media.handle(command_for(target={"kind": "creative", "id": "creative-1"}))
        self.assertEqual(("refused", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("digest stored on the creative", result["message"])
        self.assertEqual([], self.child.calls)

    def test_the_creative_carries_its_stored_picture_and_a_newer_order_takes_its_place(self):
        old = {**contract_tests.example("creative")["image"], "sha256": "b" * 64}
        self.store.put("creative", contract_tests.example("creative", creative_id="creative-1", image=old))
        self.store.put("picture_job", stand_ins.stored("picture_job", {"creative_id": "creative-1", "sha256": SHA}, record_id="job-1"))
        first = self.media.handle(command_for())  # the order names the creative, so the command need not
        self.assertEqual("done", first["state"], first["message"])
        kept = self.store.get("client-a", "creative", "creative-1")
        self.assertEqual((2, first["details"]["picture"]), (kept["revision"], kept["image"]))
        self.assertIn({"kind": "creative", "id": "creative-1", "revision": 2}, first["object_refs"])
        self.store.put("creative", {**kept, "revision": 3, "image": None})  # already uploaded, not yet on the creative
        again = self.media.handle(command_for(command_id="command-2", request_key="request-2", target={"kind": "creative", "id": "creative-1"}))
        self.assertEqual("done", again["state"], again["message"])
        self.assertEqual(first["details"]["picture"], self.store.get("client-a", "creative", "creative-1")["image"])
        self.assertEqual(1, len([call for call in self.child.calls if call["script"] == "media_upload.py"]))

    def test_a_creative_of_another_campaign_is_not_given_the_picture(self):
        self.store.put("creative", contract_tests.example("creative", creative_id="creative-1", run_id="run-b", image=None))
        result = self.media.handle(command_for(target={"kind": "creative", "id": "creative-1"}))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIsNone(self.store.get("client-a", "creative", "creative-1")["image"])

    def test_a_provider_refusal_is_told_with_a_recovery_step(self):
        media, host, store, clock, child = build(child=ScriptedChild(upload_world="refuses"))
        result = media.handle(command_for())
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertEqual([], result.get("pictures", []))
        self.assertEqual([], store.find("client-a", media_library.RECORD_KIND, run_id="run-a"))

    def test_a_missing_skill_or_named_setting_is_reported(self):
        media, host, store, clock, child = build(skills={})
        result = media.handle(command_for())
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual([], child.calls)
        settings = {"GOHIGHLEVEL_LOCATION_ID": "location-a", "MODEL_API_KEY": "fixture-model-key"}
        media, host, store, clock, child = build(settings=settings)
        result = media.handle(command_for())
        self.assertEqual(("refused", "unavailable"), (result["state"], result["failure_code"]))
        self.assertIn("GOHIGHLEVEL_API_KEY", result["message"])
        self.assertNotIn("fixture-token-not-a-secret", repr(result))
        self.assertNotIn("fixture-model-key", repr(result))

    def test_no_secret_value_reaches_results_records_or_children(self):
        result = self.media.handle(command_for())
        record = self.records_of()[0]
        for name in ("GOHIGHLEVEL_API_KEY", "MODEL_API_KEY"):
            self.assertNotIn(SETTINGS[name], json.dumps(result) + json.dumps(record) + repr(self.host.children))
        for call in self.child.calls:
            self.assertIn("env_names", call)
            self.assertNotIn(SETTINGS["GOHIGHLEVEL_API_KEY"], json.dumps(call["request"]))
            self.assertNotIn(SETTINGS["MODEL_API_KEY"], json.dumps(call["request"]))


class TestA3MediaReference(MediaCase):
    """F14-A3"""

    def test_result_names_the_picture_by_its_media_library_reference(self):
        result = self.media.handle(command_for())
        self.assertEqual("done", result["state"], result["message"])
        records.check("result", result)
        picture = result["details"]["picture"]
        self.assertEqual({"media_id", "file", "sha256", "address"}, set(picture))
        self.assertEqual([picture], result["pictures"])
        self.assertEqual({"media_id": "media-1", "file": FILE, "sha256": SHA,
                          "address": "https://media.example.com/ad-1.png"}, picture)
        self.assertEqual({"picture", "checked_by"}, set(result["details"]))
        schema, file = validate.resolve("#/$defs/picture_ref", "common.json")
        self.assertEqual([], validate.problems(picture, schema, file, "picture"))
        body = self.records_of()[0]["body"]
        self.assertEqual(picture, body["picture"])
        creative = contract_tests.example("creative", image=picture)
        records.check("creative", creative)
        brief = contract_tests.shape("ad_match_brief", image=picture)
        records.check_shape("ad_match_brief", brief)
        self.assertEqual(creative["image"], brief["image"])

    def test_the_stored_upload_attaches_qc_rights_placement_and_digest(self):
        self.media.handle(command_for())
        record = self.records_of()[0]
        records.check("stored_record", record)
        body = record["body"]
        self.assertTrue(record["record_id"].startswith("media-upload-"))
        self.assertEqual(("complete", SHA, "Made for this client", "Square feed ad", "api"),
                         (body["state"], body["sha256"], body["usage_rights"], body["placement"], body["transport"]))
        qc = body["image_qc"]
        self.assertEqual(("pass", True, 9.1, [], "",
                          "session-reviewer-1", "reviewer-model", "writer-model", SHA),
                         (qc["decision"], qc["pass"], qc["average"], qc["triggered_autofails"], qc["overlay_seen"],
                          qc["reviewer_session"], qc["reviewer_model"], qc["author_model"], qc["reviewed_sha256"]))
        self.assertEqual({"mode": "folders", "id": "folder-1", "name": "UFA run-a"}, body["folder"])
        self.assertEqual("media-1", body["media"]["file_id"])
        self.assertTrue(body["liveness"]["live"])
        self.assertTrue(body["liveness"]["decodes"])

    def test_the_same_bytes_are_one_upload_and_one_reference(self):
        first = self.media.handle(command_for())
        second = self.media.handle(command_for(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", first["state"])
        self.assertEqual(first["details"]["picture"], second["details"]["picture"])
        self.assertEqual(1, len(self.uploads()))
        self.assertEqual(1, len(self.reviews()))
        self.assertEqual(1, len(self.records_of()))

    def test_the_same_bytes_in_a_second_run_reuse_the_same_reference(self):
        files = {("client-a", "run-a", FILE): FILE_BYTES, ("client-a", "run-b", FILE): FILE_BYTES}
        media, host, store, clock, child = build(files=files)
        first = media.handle(command_for())
        second = media.handle(command_for(run_id="run-b", command_id="command-2", request_key="request-2"))
        self.assertEqual(("done", "done"), (first["state"], second["state"]),
                         f"first={first['message']} second={second['message']}")
        self.assertEqual(first["details"]["picture"], second["details"]["picture"])
        self.assertEqual(1, len([call for call in child.calls if call["script"] == "media_upload.py"]))
        self.assertEqual(1, len([call for call in child.calls if call["script"] == "media_review.py"]))
        self.assertEqual(1, len(store.find("client-a", media_library.RECORD_KIND)))

    def test_an_unknown_upload_is_never_sent_twice(self):
        media, host, store, clock, child = build(child=ScriptedChild(upload_world="no_answer"))
        first = media.handle(command_for())
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (first["state"], first["failure_code"], first["retry"]))
        self.assertEqual([], first.get("pictures", []))
        self.assertEqual("unverified", store.find("client-a", media_library.RECORD_KIND, run_id="run-a")[0]["body"]["state"])
        second = media.handle(command_for(command_id="command-2", request_key="request-2"))
        self.assertEqual(("unknown", "after_reconcile"), (second["state"], second["retry"]))
        self.assertEqual(1, len([call for call in child.calls if call["script"] == "media_upload.py"]))

    def test_a_stored_picture_with_changed_overlay_is_refused(self):
        self.store.put("creative", contract_tests.example("creative", creative_id="creative-1",
                                                          overlay="Outline it tonight", image=None))
        self.assertEqual("done", self.media.handle(command_for())["state"])
        self.store.put("creative", contract_tests.example("creative", creative_id="creative-1", revision=2,
                                                          overlay="A different overlay", image=None))
        result = self.media.handle(command_for(command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("overlay", result["message"])
        self.assertEqual(1, len(self.uploads()))


class TestHelperEntryPoints(unittest.TestCase):
    """The real child scripts refuse before any provider call, with the JSON the module reads."""

    def helper(self, name, request):
        script = Path(media_library.__file__).resolve().with_name(name)
        done = subprocess.run([sys.executable, str(script)], input=json.dumps(request), text=True,
                              capture_output=True, env={"PATH": os.environ.get("PATH", "")}, timeout=30)
        return done.returncode, json.loads(done.stdout)

    def test_upload_helper_names_a_missing_setting(self):
        code, answer = self.helper("media_upload.py", {"operation": "store", "location_id": "location-a",
                                                       "image_b64": "", "sha256": "0" * 64})
        self.assertEqual((1, "missing_setting", "GOHIGHLEVEL_API_KEY"), (code, answer["error_code"], answer["error"]))

    def test_upload_child_refuses_bytes_that_do_not_match_the_digest(self):
        uploader, printed = mock.Mock(), io.StringIO()
        uploader.upload_media.return_value = {}  # were it ever reached, no address comes back to be opened
        request = {"operation": "store", "location_id": "location-a", "image_b64": base64.b64encode(PNG).decode("ascii"),
                   "sha256": hashlib.sha256(b"other bytes").hexdigest()}
        with mock.patch.dict(os.environ, SETTINGS), mock.patch("sys.stdin", io.StringIO(json.dumps(request))), \
                mock.patch.object(media_upload, "_load_ghl_media", return_value=uploader), contextlib.redirect_stdout(printed):
            code = media_upload.main()
        answer = json.loads(printed.getvalue())
        self.assertEqual((1, "invalid_input", "the picture bytes do not match sha256"),
                         (code, answer["error_code"], answer["error"]))
        self.assertEqual([], uploader.mock_calls)

    def test_the_returned_address_is_opened_under_a_name_the_librarys_host_answers(self):
        """https://files.leadconnectorhq.com refuses Python's own name with 403 (error code 1010)."""
        class Host(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                refused = "python" in self.headers.get("User-Agent", "").lower()
                self.send_response(403 if refused else 200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(b"error code: 1010" if refused else PNG)

        server = http.server.HTTPServer(("127.0.0.1", 0), Host)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        answer = media_upload.check_link(f"http://127.0.0.1:{server.server_port}/file/1/picture.png")
        self.assertEqual((True, 200), (answer["live"], answer["http"]))

    def test_review_helper_refuses_without_a_proven_wire_format(self):
        code, answer = self.helper("media_review.py", {"operation": "review", "wire_format": "anthropic_messages"})
        self.assertEqual((1, "unavailable"), (code, answer["error_code"]))


if __name__ == "__main__":
    unittest.main()
