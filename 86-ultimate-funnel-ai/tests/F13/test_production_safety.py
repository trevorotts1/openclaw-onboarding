"""F13-A2: no charged replay, duplicate submit, unknown model maximum, incompatible prompt band
or unsupervised retry; plus the exact render and placement checks of the feature entry."""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ufa.core.contracts import interfaces  # noqa: E402
from ufa.adapters.graphics import billing, graphics, render  # noqa: E402
import support  # noqa: E402


def make(**changes):
    return support.ask("picture.make", **changes)


def collect(**changes):
    return support.ask("picture.collect", **changes)


def jobs(built):
    return built.store.find("client-a", "picture_job", run_id="run-a")


class TestOneOrderAndNoReplay(unittest.TestCase):
    """F13-A2: charged replay and duplicate submit"""

    def test_the_order_is_made_once_and_its_job_kept(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        first = built.module.handle(make())
        self.assertEqual("done", first["state"], first["message"])
        self.assertEqual({"task_id": "task-1", "ready": False, "file": None, "sha256": None, "cost": None},
                         first["details"])
        prompt = support.compliant_prompt().strip()
        key = graphics.job_key_for("client-a", "creative-1", 1, prompt, 1500, 1500)
        job = built.store.get("client-a", "picture_job", key)
        self.assertIsNotNone(job)
        body = job["body"]
        self.assertEqual(("submitted", "task-1", "gpt-image-2-6/sunburst-text-to-image"),
                         (body["state"], body["task_id"], body["model_id"]))
        self.assertEqual([support.COPY], body["copy"])
        self.assertEqual("This client's own ads and pages", body["usage_scope"])
        self.assertEqual(["facebook_feed"], body["placements"])
        self.assertEqual((1500, 1500), (body["width"], body["height"]))
        self.assertEqual(19400, body["prompt_chars"])
        self.assertEqual(20000, body["prompt_max"])
        self.assertEqual(hashlib.sha256(prompt.encode("utf-8")).hexdigest(), body["prompt_sha256"])
        self.assertEqual({"amount_minor": 50, "currency": "USD"}, body["reserved_cost_limit"])
        self.assertEqual({"amount_minor": 6, "currency": "USD"}, body["estimated_cost"])
        self.assertEqual(("grant:approval-1", "approval-1"), (body["grant_id"], body["approval_id"]))
        after_first = len(built.fake.log)
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))
        # A second command for the same creative, prompt, size and revision never orders again.
        second = built.module.handle(make(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", second["state"])
        self.assertEqual(first["details"], second["details"])
        self.assertEqual(after_first, len(built.fake.log), "no helper is called for an existing job")
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))
        self.assertEqual(1, len(jobs(built)))

    def test_a_second_operator_holds_the_job_key_and_cannot_submit_twice(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        prompt = support.compliant_prompt().strip()
        key = graphics.job_key_for("client-a", "creative-1", 1, prompt, 1500, 1500)
        held = built.store.take_lease("client-a", f"picture:{key[:40]}", "other-worker", 300)
        self.assertIsNotNone(held)
        blocked = built.module.handle(make())
        self.assertEqual(("refused", "conflict", "after_reconcile"),
                         (blocked["state"], blocked["failure_code"], blocked["retry"]))
        self.assertEqual(0, len(support.calls(built.fake, 74, "submit")))
        self.assertIsNone(built.store.get("client-a", "picture_job", key))
        built.store.give_back(held)
        done = built.module.handle(make(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", done["state"])
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))

    def test_an_order_with_no_answer_is_unknown_and_is_never_resent(self):
        built = support.World("no_answer", seed=False)
        self.addCleanup(built.close)
        first = built.module.handle(make())
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (first["state"], first["failure_code"], first["retry"]))
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))
        job = jobs(built)[0]
        self.assertEqual(("submitting_uncertain", None), (job["body"]["state"], job["body"]["task_id"]))
        second = built.module.handle(make(command_id="command-2", request_key="request-2"))
        self.assertEqual("unknown", second["state"])
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")), "a begun order is never sent again")
        self.assertEqual(1, len(jobs(built)))

    def test_a_provider_refusal_is_told_and_never_retried_by_itself(self):
        built = support.World("refuses", seed=False)
        self.addCleanup(built.close)
        first = built.module.handle(make())
        self.assertEqual(("failed", "provider_refused", "never"),
                         (first["state"], first["failure_code"], first["retry"]))
        self.assertTrue(first["recovery_action"])
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))
        self.assertEqual("failed", jobs(built)[0]["body"]["state"])
        second = built.module.handle(make(command_id="command-2", request_key="request-2"))
        self.assertEqual("failed", second["state"])
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))

    def test_a_collect_that_times_out_waits_and_then_finishes_without_ordering(self):
        fake = support.FakeChild("works", wait_plan=["running"])
        built = support.World("works", fake=fake)
        self.addCleanup(built.close)
        still = built.module.handle(collect())
        self.assertEqual("done", still["state"])
        self.assertFalse(still["details"]["ready"])
        self.assertEqual(1, len(support.calls(fake, 74, "wait")))
        self.assertEqual(0, len(support.calls(fake, 74, "save")))
        done = built.module.handle(collect(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", done["state"])
        self.assertTrue(done["details"]["ready"])
        self.assertEqual(2, len(support.calls(fake, 74, "wait")))
        self.assertEqual(1, len(support.calls(fake, 74, "save")))
        self.assertEqual(0, len(support.calls(fake, 74, "submit")))
        again = built.module.handle(collect(command_id="command-3", request_key="request-3"))
        self.assertEqual(done["details"], again["details"])
        self.assertEqual(2, len(support.calls(fake, 74, "wait")))
        self.assertEqual(1, len(support.calls(fake, 74, "save")), "a saved picture is never fetched or ordered again")

    def test_a_changed_prompt_is_a_new_job_key_and_a_new_order(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        first = built.module.handle(make())
        self.assertEqual("task-1", first["details"]["task_id"])
        built.store.put("picture_brief", support.World._brief(revision=2, prompt=support.compliant_prompt(19300)))
        second = built.module.handle(make(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", second["state"], second["message"])
        self.assertEqual("task-2", second["details"]["task_id"])
        self.assertEqual(2, len(support.calls(built.fake, 74, "submit")))
        self.assertEqual(2, len({j["record_id"] for j in jobs(built)}))

    def test_a_failed_save_is_retried_only_by_a_later_collect_never_by_an_order(self):
        fake = support.FakeChild("works", save_fail=True)
        built = support.World("works", fake=fake)
        self.addCleanup(built.close)
        first = built.module.handle(collect())
        self.assertEqual(("failed", "unavailable", "same_request"),
                         (first["state"], first["failure_code"], first["retry"]))
        self.assertEqual("submitted", jobs(built)[0]["body"]["state"], "a save failure does not fail the picture")
        self.assertEqual(0, len(support.calls(fake, 74, "submit")))
        fake.save_fail = False
        second = built.module.handle(collect(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", second["state"], second["message"])
        self.assertTrue(second["details"]["ready"])
        self.assertEqual(2, len(support.calls(fake, 74, "save")))
        self.assertEqual(0, len(support.calls(fake, 74, "submit")))


class TestPromptBandAndModelMaximum(unittest.TestCase):
    """F13-A2: unknown model maximum and incompatible prompt band"""

    def test_an_unknown_prompt_maximum_stops_before_reserve_or_submit(self):
        fake = support.FakeChild("works", max_chars=None)
        built = support.World("works", seed=False, fake=fake)
        self.addCleanup(built.close)
        result = built.module.handle(make())
        self.assertEqual("failed", result["state"])
        self.assertIn("maximum is unknown", result["message"])
        self.assertEqual(1, len(support.calls(fake, 66, "select")))
        self.assertEqual(1, len(support.calls(fake, 74, "prompt-budget")))
        self.assertEqual([], support.calls(fake, 74, "price"))
        self.assertEqual([], support.calls(fake, 74, "submit"))
        self.assertEqual([], support.calls(fake, 45, None))
        self.assertEqual([], jobs(built))

    def test_no_compatible_interval_with_the_older_requirement_stops(self):
        for max_chars in (3000, 25000):
            fake = support.FakeChild("works", max_chars=max_chars)
            built = support.World("works", seed=False, fake=fake)
            self.addCleanup(built.close)
            result = built.module.handle(make())
            self.assertEqual("failed", result["state"], max_chars)
            self.assertIn("no compatible prompt band", result["message"])
            self.assertEqual("never", result["retry"])
            self.assertEqual([], support.calls(fake, 74, "price"))
            self.assertEqual([], support.calls(fake, 74, "submit"))
            self.assertEqual([], jobs(built))

    def test_the_80_percent_lower_bound_and_95_to_100_percent_target_both_pass(self):
        for length in (17500, 19500):
            built = support.World("works", seed=False, brief_changes={"prompt": support.compliant_prompt(length)})
            self.addCleanup(built.close)
            result = built.module.handle(make())
            self.assertEqual("done", result["state"], f"{length}: {result['message']}")
            self.assertEqual(length, jobs(built)[0]["body"]["prompt_chars"])

    def test_a_prompt_below_the_floor_or_above_the_maximum_stops(self):
        for length, phrase in ((15999, "below the 16000-char floor"), (20500, "above the 20000-char maximum")):
            built = support.World("works", seed=False, brief_changes={"prompt": "x" * length})
            self.addCleanup(built.close)
            result = built.module.handle(make())
            self.assertEqual("failed", result["state"], length)
            self.assertIn(phrase, result["message"])
            self.assertEqual([], support.calls(built.fake, 45, None))
            self.assertEqual([], support.calls(built.fake, 74, "price"))
            self.assertEqual([], support.calls(built.fake, 74, "submit"))
            self.assertEqual([], jobs(built))

    def test_the_independent_prompt_check_must_pass_before_a_reserve(self):
        built = support.World("works", seed=False, fake=support.FakeChild("works", validator_exit=6))
        self.addCleanup(built.close)
        result = built.module.handle(make())
        self.assertEqual("failed", result["state"])
        self.assertIn("independent prompt check failed", result["message"])
        self.assertEqual(1, len(support.calls(built.fake, 45, "prompt-band")))
        self.assertEqual([], support.calls(built.fake, 74, "price"))
        self.assertEqual([], support.calls(built.fake, 74, "submit"))
        self.assertEqual([], jobs(built))

    def test_a_thin_scaffold_is_refused_never_padded(self):
        built = support.World("works", seed=False, brief=False)
        self.addCleanup(built.close)
        result = built.module.handle(make())
        self.assertEqual("failed", result["state"])
        self.assertIn("below the 16000-char floor", result["message"])
        self.assertIn("never padding", result["message"])
        self.assertEqual([], support.calls(built.fake, 74, "submit"))
        self.assertEqual([], jobs(built))

    def test_the_estimate_must_fit_the_approved_cost_limit(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        cheap = make(inputs={"creative_id": "creative-1", "width": 1500, "height": 1500,
                             "cost_limit": {"amount_minor": 5, "currency": "USD"}})
        result = built.module.handle(cheap)
        self.assertEqual("failed", result["state"])
        self.assertIn("above the approved cost limit", result["message"])
        self.assertEqual([], support.calls(built.fake, 74, "submit"))
        self.assertEqual([], jobs(built))

    def test_price_plan_refuses_other_currencies_and_missing_rates(self):
        env = {"state": "validated", "data": {"preflight_required": 10.17}}
        problem, _ = graphics.price_plan(env, {"amount_minor": 50, "currency": "EUR"}, 0.005)
        self.assertIn("USD", problem)
        problem, _ = graphics.price_plan(env, {"amount_minor": 50, "currency": "USD"}, None)
        self.assertIn("credit rate", problem)
        problem, estimate = graphics.price_plan(env, {"amount_minor": 50, "currency": "USD"}, 0.005)
        self.assertIsNone(problem)
        self.assertEqual({"amount_minor": 6, "currency": "USD"}, estimate)


class TestApprovalAndScope(unittest.TestCase):
    """Universal rows U2 and U3 on the graphics module"""

    def test_a_missing_wrong_expired_or_small_approval_stops_before_any_helper(self):
        cases = []
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        cases.append(("no approval refs", built, make(approval_refs=[])))
        built2 = support.World("works", seed=False)
        self.addCleanup(built2.close)
        request = copy.deepcopy(built2.approvals.read("client-a", "approval-1")["request"])
        request["object"]["revision"] = 2
        built2._plant_approval(request=request)
        cases.append(("other revision", built2, make()))
        built3 = support.World("works", seed=False)
        self.addCleanup(built3.close)
        request = copy.deepcopy(built3.approvals.read("client-a", "approval-1")["request"])
        request["expires_at"] = "2026-12-22T14:00:00Z"
        built3._plant_approval(request=request)
        cases.append(("expired", built3, make()))
        built4 = support.World("works", seed=False)
        self.addCleanup(built4.close)
        cases.append(("over the limit", built4, make(inputs={
            "creative_id": "creative-1", "width": 1500, "height": 1500,
            "cost_limit": {"amount_minor": 100, "currency": "USD"}})))
        for name, world, command in cases:
            result = world.module.handle(command)
            self.assertEqual(("refused", "not_authorized", "after_owner"),
                             (result["state"], result["failure_code"], result["retry"]), name)
            self.assertEqual([], world.fake.log, name)
            self.assertEqual([], jobs(world), name)

    def test_the_yes_is_asked_again_at_the_moment_of_the_order(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        seen, inner = [], built.authority.check

        def counting(command, kind, object_ref, *, amount=None):
            seen.append(kind)
            return inner(command, kind, object_ref, amount=amount)

        built.authority.check = counting
        self.assertEqual("done", built.module.handle(make())["state"])
        self.assertEqual(["paid_asset_budget", "paid_asset_budget"], seen)

    def test_a_yes_revoked_before_the_order_stops_that_order(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)

        class RevokedBeforeOrder:
            def __init__(self, wrapped):
                self.wrapped, self.calls = wrapped, 0

            def check(self, command, kind, object_ref, *, amount=None):
                self.calls += 1
                if self.calls == 2:
                    raise interfaces.NotAuthorized("the owner revoked the yes before the order")
                return self.wrapped.check(command, kind, object_ref, amount=amount)

        guard = RevokedBeforeOrder(built.authority)
        built.module.authority = guard
        result = built.module.handle(make())
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual(2, guard.calls)
        self.assertEqual([], support.calls(built.fake, 74, "submit"))
        self.assertEqual([], jobs(built))

    def test_a_creative_from_another_campaign_is_refused(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        result = built.module.handle(make(run_id="run-b"))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual([], built.fake.log)

    def test_a_missing_skill_and_a_refused_model_are_told(self):
        built = support.World("works", seed=False, fake=support.FakeChild("works", model_answer={
            "valid": False, "selected_model_id": None, "reason": "no compatible route", "alternative": None}))
        self.addCleanup(built.close)
        result = built.module.handle(make())
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("No model was selected", result["message"])
        self.assertEqual([], support.calls(built.fake, 74, "submit"))
        built.host.skills = {}
        missing = built.module.handle(make(command_id="command-2", request_key="request-2"))
        self.assertEqual(("failed", "unavailable"), (missing["state"], missing["failure_code"]))
        self.assertIn("Skill 66", missing["message"])


class TestRenderAndPlacement(unittest.TestCase):
    """The feature entry: verify the exact square render and required placement adaptations"""

    def test_a_size_that_does_not_fit_the_placement_is_refused_before_ordering(self):
        built = support.World("works", seed=False, brief_changes={"placements": ["facebook_story"]})
        self.addCleanup(built.close)
        result = built.module.handle(make())
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("does not fit the facebook_story placement", result["message"])
        self.assertEqual([], built.fake.log)
        self.assertEqual([], jobs(built))

    def test_a_story_render_is_ordered_at_its_own_aspect_and_verified_exactly(self):
        fake = support.FakeChild("works", render_size=(1080, 1920))
        built = support.World("works", seed=False, brief_changes={"placements": ["facebook_story"]}, fake=fake)
        self.addCleanup(built.close)
        made = built.module.handle(make(inputs={"creative_id": "creative-1", "width": 1080, "height": 1920,
                                                "cost_limit": {"amount_minor": 50, "currency": "USD"}}))
        self.assertEqual("done", made["state"], made["message"])
        job = jobs(built)[0]
        key = job["body"]["job_key"]
        self.assertEqual(["facebook_story"], job["body"]["placements"])
        raw = built.host.fetch_file("client-a", "run-a", f"pictures/{key}/request.json").decode("utf-8")
        sent = json.loads(raw)
        self.assertEqual({"aspect_ratio": "9:16", "resolution": "2K"}, {
            "aspect_ratio": sent["input"]["aspect_ratio"], "resolution": sent["input"]["resolution"]})
        done = built.module.handle(collect(inputs={"task_id": "task-1"}))
        self.assertEqual("done", done["state"], done["message"])
        self.assertTrue(done["details"]["ready"])
        self.assertEqual(("1080", "1920"), tuple(str(x) for x in render.image_size(
            built.host.fetch_file("client-a", "run-a", done["details"]["file"]))))

    def test_a_render_that_is_not_the_ordered_square_is_refused_and_saved_never(self):
        fake = support.FakeChild("works", render_size=(1500, 1600))
        built = support.World("works", fake=fake)
        self.addCleanup(built.close)
        result = built.module.handle(collect())
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("1500x1600", result["message"])
        self.assertIn("not the ordered 1500x1500", result["message"])
        self.assertEqual("failed", jobs(built)[0]["body"]["state"])
        self.assertEqual(0, len(support.calls(fake, 74, "submit")))
        again = built.module.handle(collect(command_id="command-2", request_key="request-2"))
        self.assertEqual("failed", again["state"])
        self.assertEqual(1, len(support.calls(fake, 74, "wait")), "a failed render is never re-ordered")
        self.assertEqual(1, len(support.calls(fake, 74, "save")))
        for content in (b"not a picture", support.png_bytes(2048, 2048) + b"\x00", b""):
            problem = render.render_problem(content, 1500, 1500, ["facebook_feed"])
            self.assertIsNotNone(problem)

    def test_collect_saves_the_exact_square_master_and_its_cost(self):
        built = support.World("works")
        self.addCleanup(built.close)
        result = built.module.handle(collect())
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual("task-1", details["task_id"])
        self.assertTrue(details["ready"])
        self.assertTrue(details["file"].startswith("runs/client-a/run-a/pictures/seed-job/"), details["file"])
        content = built.host.fetch_file("client-a", "run-a", details["file"])
        self.assertEqual(support.png_bytes(1500, 1500), content)
        self.assertEqual(hashlib.sha256(content).hexdigest(), details["sha256"])
        self.assertEqual({"amount_minor": 6, "currency": "USD"}, details["cost"])
        body = jobs(built)[0]["body"]
        self.assertEqual(("ready", details["file"], details["sha256"], 12),
                         (body["state"], body["file"], body["sha256"], body["credits_consumed"]))

    def test_collect_refuses_unknown_tasks_other_clients_and_other_creatives(self):
        built = support.World("works")
        self.addCleanup(built.close)
        cases = (
            ("unknown task", collect(inputs={"task_id": "task-404"}), "missing_prerequisite"),
            ("other client", collect(client_id="client-b"), "missing_prerequisite"),
            ("other creative", collect(target={"kind": "creative", "id": "creative-2"}), "invalid_input"),
        )
        for name, command, code in cases:
            result = built.module.handle(command)
            self.assertEqual(("refused", code), (result["state"], result["failure_code"]), name)
        self.assertEqual([], built.fake.log, "no helper runs for a collect that does not match a job")

    def test_collect_with_no_answer_is_unknown_and_a_failed_task_stays_failed(self):
        built = support.World("no_answer")
        self.addCleanup(built.close)
        unknown = built.module.handle(collect())
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (unknown["state"], unknown["failure_code"], unknown["retry"]))
        self.assertEqual(1, len(support.calls(built.fake, 74, "wait")))
        self.assertEqual(0, len(support.calls(built.fake, 74, "save")))
        self.assertEqual("submitted", jobs(built)[0]["body"]["state"])
        refused = support.World("refuses")
        self.addCleanup(refused.close)
        failed = refused.module.handle(collect())
        self.assertEqual(("failed", "provider_refused"), (failed["state"], failed["failure_code"]))
        self.assertEqual("failed", jobs(refused)[0]["body"]["state"])
        again = refused.module.handle(collect(command_id="command-2", request_key="request-2"))
        self.assertEqual("failed", again["state"])
        self.assertEqual(1, len(support.calls(refused.fake, 74, "wait")), "a failed task is not polled again")


if __name__ == "__main__":
    unittest.main()
