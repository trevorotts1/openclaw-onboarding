"""RUN-FOLLOWUP-FINISH: the follow-up from its written words to an earlier one put back, and what comes after a test has ended.

Both walks type every step at the run script. Skill 50's own entry and its checks are the real ones, on the run its own golden
example ships; Skill 71's builder and the client's learning ledger are the real ones too. Played as in the two walks used here:
the client's account, OpenClaw, Command Center's inbox, the measured looks and the days that pass.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_only_in_tests as follow  # noqa: E402
import test_whole_path as whole  # noqa: E402

entry = follow.entry
SKILL50 = "50-email-engine"


def without_tests(walk):
    """The walk's box and hands, and none of its own tests again."""
    return type("Hands", (walk,), {name: None for name in dir(walk) if name.startswith("test_")})


class TestAFollowUpIsWrittenAndAnEarlierOnePutBack(without_tests(follow.TestWhatOnlyATestWroteBefore)):
    def setUp(self):
        super().setUp()
        (self.box / "skills" / SKILL50).symlink_to(entry.REPO / SKILL50)
        # the account keeps what a restore put there, until its trigger is changed again
        played = follow.CAF.replace('skill44.active = world["active"]', '''skill44.active, skill44.restored = world["active"], world.setdefault("restored", {})
    if "patch-trigger" in argv:
        world["restored"].clear()''')
        self.program("box/tools/convert-and-flow-cli/.venv/bin/played.py", played)

    def test_the_written_emails_are_drafted_switched_on_and_the_earlier_follow_up_put_back(self):
        inbox = self.owners_inbox()
        self.built()
        self.installed()
        plan = self.ask("form.prerequisites", {"page_key": "solo", "tags": ["ufa-solo-a"], "fields": [
            {"key": "visit_ref", "label": "Visit", "type": "hidden"}, {"key": "aud", "label": "Audience", "type": "hidden"}]},
            *self.yes(inbox, "automation_write", "form.prerequisites", follow.FORM))
        form = self.ask("form.build", {"page_key": "solo", "version": "A", "plan_file": plan["plan_file"]})["form_id"]
        self.live()

        asked = {"offer_revision": 1, "emails": 10, "audience": "Solo owners"}
        self.assertIn("missing working/copy/brief.json", self.refused("follow_up.write", asked, code=4), "the agent is told what is missing")

        # Skill 50's author leaves the locked brief, the chosen sequence and the words; nobody has been asked for a send yet
        golden, working = entry.REPO / SKILL50 / "examples/golden-landing-10", self.run_dir / "email/working"
        (working / "copy").mkdir(parents=True)
        for name in ("brief.json", "emails.json"):
            shutil.copy(golden / name, working / "copy" / name)
        (working / "routing").mkdir()
        (working / "routing/email-match.json").write_text(json.dumps({"skill": "email-engine", "resolved": {
            "sequence_id": "sequence-landing-page-10-promo", "objective_id": "objective-promotional", "framework_ids": ["framework-pas"]}}), encoding="utf-8")
        emails = self.ask("follow_up.write", asked)["emails"]
        self.assertEqual(10, len(emails))
        self.assertTrue((working / "qc/email_qc_report.json").is_file(), "Skill 50's own checks ran")

        draft = self.ask("follow_up.draft", {"page_key": "solo", "form_id": form, "start_tag": "ufa-solo-a", "re_entry": "once", "emails": emails},
                         *self.yes(inbox, "automation_write", "follow_up.draft", follow.FLOW),
                         *self.yes(inbox, "plan_build", "follow_up.draft", follow.FLOW, plan_answers={"publish": "DRAFT", "reentry": "ONCE"}))
        flow = draft["workflow_id"]
        thing = {"kind": "workflow", "id": flow}
        self.ask("follow_up.review", {"page_key": "solo", "review": {
            "workflow_id": flow, "builder_model": "builder-model", "reviewer_model": "reviewer-model", "passed": True,
            "qc": {"exit_code": 0, "checklist_complete": True}}})

        def switched_on():
            return self.ask("follow_up.turn_on", {"workflow_id": flow}, *self.yes(inbox, "publish", "follow_up.turn_on", thing),
                            *self.yes(inbox, "automation_write", "follow_up.turn_on", thing))["switched_on"]
        self.assertTrue(switched_on())
        self.assertTrue(self.ask("follow_up.restore", {"workflow_id": flow, "snapshot_file": draft["export_file"]},
                                 *self.yes(inbox, "automation_write", "follow_up.restore", thing))["read_back"])
        [wiring] = self.kept("automation_wiring")
        self.assertEqual(("restored", False), (wiring["body"]["state"], wiring["body"]["switched_on"]))
        self.assertTrue(switched_on(), "what was put back can be switched on again")


class TestWhatComesAfterATestHasEnded(without_tests(whole.TestFromTheOwnersYesToAPromotedWinner)):
    def setUp(self):
        self.promoted, self.inbox = None, None
        super().setUp()
        account = self.asked_of_the_account.with_name("account.py")
        text = account.read_text(encoding="utf-8")
        self.assertIn('or "page-b"', text)
        account.write_text(text.replace('or "page-b"', '''or ["page-b", "page-c", "page-d"][len([
            one for one in before if one["operation"] == "funnels.split_variant" and one["inputs"].get("expected_variant_id") is None])]'''), encoding="utf-8")

    def owners_inbox(self):
        self.inbox = super().owners_inbox()
        return self.inbox

    def owners_yes(self, experiment_id, action, plan):
        return self.agreed(self.inbox, "traffic_routing", action, {
            "kind": "experiment", "id": experiment_id, "revision": self.experiment(experiment_id)["revision"]}, plan)

    def experiment(self, experiment_id):
        return next(one for one in self.kept("experiment") if one["experiment_id"] == experiment_id)

    def ask(self, action, inputs, *more, state="done"):
        if action == "finish.promote" and inputs.get("operator_confirmed") and not self.promoted:
            # the owner says "done" one moment before Convert & Flow shows it: the page still answers with version A
            test = inputs["experiment_id"]
            steps = super().ask("finish.operator_required", {"experiment_id": test, "keep": inputs["keep"]}, *more[2:], state="waiting_on_owner")["steps"]
            self.assertTrue(any("page-b" in step for step in steps))
            shown = self.live.read_text(encoding="utf-8")
            self.show_visitors("page-1")
            self.typed("--client", whole.CLIENT, "--run", whole.RUN, "--action", action, "--inputs-file", self.file("early.json", inputs), *more, code=4)
            self.assertEqual("unresolved", self.experiment(test)["state"])
            self.live.write_text(shown, encoding="utf-8")
            more = (*self.owners_yes(test, "split.finish", "End the split and keep version B."), *more[2:])
            self.promoted = super().ask(action, inputs, *more, state=state)
            return self.promoted
        return super().ask(action, inputs, *more, state=state)

    def test_an_early_done_is_settled_and_the_ledger_leads_to_the_next_test(self):
        whole.TestFromTheOwnersYesToAPromotedWinner.test_two_versions_are_split_and_the_winner_becomes_the_page(self)
        self.assertEqual((True, "B1"), (self.promoted["ledger_written"], self.promoted["next_idea"]))
        # the next test is made on another computer, as in the app: the records are there and the ledger's file is not
        [ledger] = (self.box / "workspace").rglob("ledger.jsonl")
        ledger.unlink()

        again = self.registered("B1", 2, "test-2")
        started = self.ask("split.start", {"experiment_id": again}, *self.owners_yes(again, "split.start", "Split the visitors of the solo page evenly."))
        self.assertEqual({"A": "page-b", "B": "page-c"}, started["page_ids"])

        # version A holds this time, so nothing on the page changes
        self.pass_days(1)
        forms = {one["body"]["version"]: one["body"]["form_id"] for one in self.kept("form_copy")}
        people = [(version, f"second-{version.lower()}-{n}") for version in "AB" for n in range(60)]
        self.counted("sign_up", [{"source_record_id": f"signup-{who}", "form_id": forms[version], "channel": "web_form", "state": "completed",
                                  "environment": "live", "occurred_at": self.at(hours=-1), "contact_id": f"contact-{who}", "consent": "granted"}
                                 for version, who in people])
        self.pass_days(14)
        target = ("--target-file", self.file("second.json", {"kind": "experiment", "id": again}))
        self.ask("finish.end", {"experiment_id": again, "cohort_cutoff": self.at(minutes=-1)}, *target)
        self.pass_days(8)
        lines = [{"version": "A", "visits": 1000, "sign_ups": 170}, {"version": "B", "visits": 1000, "sign_ups": 100}]
        asked = self.ask("test.give_numbers", {"experiment_id": again, "numbers": lines}, state="waiting_on_owner")
        self.inbox.owner_decides(asked["approval_id"], via="chat")
        self.ask("test.give_numbers", {"experiment_id": again, "numbers": lines}, "--approval", asked["approval_id"])
        decided = self.ask("test.decide", {"experiment_id": again})
        self.assertEqual("keep_a", decided["verdict"])
        kept = self.ask("finish.promote", {
            "experiment_id": again, "keep": "A", "decision_id": decided["decision_id"], "release_id": "release-2", "baseline_revision": 2,
            "challenger_revision": 2, "operator_confirmed": True}, *self.owners_yes(again, "split.finish", "End the split and keep version A."), *target)
        self.assertEqual((True, "B2"), (kept["ledger_written"], kept["next_idea"]))

        promise = json.loads((self.run_dir / "page/solo/ad-match.json").read_text(encoding="utf-8"))["promise"]  # the page still opens with it
        # B2 needs a picture the owner pays for; an owner who wants none goes on with the idea after it
        self.registered("B3", 2, "test-3", {"claim": f"{promise} One hour is enough."})

    def registered(self, idea, from_revision, name, words=None):
        """Version B as the next idea, its place in the destination, and the test on it."""
        if words:  # what the copy stage writes for an idea that changes words
            folder = self.run_dir / "page/solo"
            (folder / "version-b-changes.json").write_text(json.dumps(words), encoding="utf-8")
            (folder / "version-b-approved-copy.md").write_text("\n".join(words.values()) + "\n", encoding="utf-8")
        built = self.ask("page.build_version_b", {"page_key": "solo", "from_revision": from_revision, "idea": idea, "number_to_move": "registration",
                                                  "reason": "One more change may bring more of the visitors in.", "picture_approval_id": None})
        [destination] = self.kept("destination")
        self.ask("destination.save", {
            **{field: destination[field] for field in ("destination_id", "promise_id", "target", "approved_tags", "default_page_key")},
            "default_approval_id": None, "pages": [
                {**page, "versions": [*(one for one in page["versions"] if one["version"] == "A"), {"version": "B", "revision": built["revision"], "page_id": None}]}
                if page["page_key"] == "solo" else page for page in destination["pages"]]})
        experiment_id = f"{whole.RUN}:solo:{name}"
        self.ask("test.register", {
            "page_key": "solo", "baseline_revision": from_revision, "challenger_revision": built["revision"], "version_b": built["version_b"],
            "metric": "registration", "min_gain_points": 5, "target_total": 1400, "min_days": 14, "max_enrollment_days": 42, "outcome_window_days": 7,
            "baseline_rate": None, "spend_limit": None, "quality": {"metric": "attendance", "window_days": 7, "max_loss_points": 5, "min_mature_per_arm": 50}},
            "--target-file", self.file(f"{name}.json", {"kind": "experiment", "id": experiment_id}))
        return experiment_id


if __name__ == "__main__":
    entry.unittest.main()
